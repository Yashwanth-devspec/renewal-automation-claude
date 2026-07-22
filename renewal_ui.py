"""
Star Health Renewal Automation — Desktop UI v3
Dark theme, macOS-compatible colored buttons, global mousewheel routing.
"""

import tkinter as tk
from tkinter import ttk, messagebox
import threading
import subprocess
import sys
import os
import csv
import re
import queue
from datetime import date, datetime

# ── Project paths ─────────────────────────────────────────────────────────────
BASE_DIR      = os.path.dirname(os.path.abspath(__file__))
PHASE1_SCRIPT = os.path.join(BASE_DIR, "phase1_scraper.py")
PHASE2_SCRIPT = os.path.join(BASE_DIR, "phase2_whatsapp.py")
CSV_PATH      = os.path.join(BASE_DIR, "renewals.csv")
CONFIG_PATH   = os.path.join(BASE_DIR, "config.py")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")

# ── Read test-mode flags from config.py text (no import, avoids side-effects) ─
def _read_test_mode():
    safe, num = False, ""
    try:
        txt = open(CONFIG_PATH, encoding="utf-8").read()
        m = re.search(r'^SAFE_TEST_MODE\s*=\s*(True|False)', txt, re.M)
        if m:
            safe = m.group(1) == "True"
        m2 = re.search(r'^TEST_NUMBER\s*=\s*["\']([^"\']+)["\']', txt, re.M)
        if m2:
            num = m2.group(1)
    except Exception:
        pass
    return safe, num

SAFE_TEST_MODE, TEST_NUMBER = _read_test_mode()

# ── Colour palette (dark theme) ───────────────────────────────────────────────
SB_BG       = "#0d1117"      # sidebar bg
SB_ACT      = "#21262d"      # active nav item
SB_HOV      = "#1c2128"      # hover nav item
SB_FG       = "#f0f6fc"      # nav text active
SB_MUT      = "#6e7681"      # nav text inactive

TB_BG       = "#161b22"      # topbar bg
TB_BOR      = "#30363d"      # topbar bottom border

CB          = "#0d1117"      # content bg
CARD        = "#161b22"      # card bg
CBOR        = "#30363d"      # card border / separator

TP          = "#f0f6fc"      # text primary
TM          = "#8b949e"      # text muted

BLUE        = "#1a56db"
BLUE_H      = "#1648c0"
GREEN       = "#0e9f6e"
GREEN_H     = "#0b8560"
AMBER       = "#f59e0b"
AMB_BG      = "#1a1200"      # amber badge bg
DIS         = "#21262d"      # disabled button bg

S_TOT       = "#f0f6fc"
S_NOT       = "#58a6ff"
S_REM       = "#3fb950"
S_PEN       = "#f59e0b"

LB          = "#010409"      # log bg
LH          = "#161b22"      # log header bg
L_OK        = "#3fb950"
L_WN        = "#d29922"
L_ER        = "#f85149"
L_DM        = "#6e7681"

TH_BG       = "#161b22"      # table header bg
TH_FG       = "#f0f6fc"
TR_ODD      = "#0d1117"
TR_EVN      = "#161b22"
TR_SEL      = "#1f3a5f"

F           = "Helvetica Neue"
FM          = "Menlo"


# ── Config helpers ────────────────────────────────────────────────────────────
def _cfg_read_raw(key):
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            for line in f:
                m = re.match(rf'^\s*{re.escape(key)}\s*=\s*(.+)', line)
                if m:
                    return m.group(1).strip()
    except Exception:
        pass
    return ""


def _cfg_clean(raw):
    """Strip inline comment then surrounding quotes."""
    val = re.sub(r'\s+#.*$', '', raw).strip()
    return val.strip("\"'")


def _cfg_read(key):
    return _cfg_clean(_cfg_read_raw(key))


def _cfg_write(key, literal):
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            lines = f.readlines()
        out = []
        for line in lines:
            m = re.match(rf'^(\s*{re.escape(key)}\s*=\s*)(.+)', line)
            out.append(f"{m.group(1)}{literal}\n" if m else line)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            f.writelines(out)
        return True
    except Exception as e:
        return str(e)


def _read_multiline_template(key):
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_cfgtmp", CONFIG_PATH)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return getattr(mod, key, "")
    except Exception:
        return ""


# ── Stats ─────────────────────────────────────────────────────────────────────
def _compute_stats():
    total = notices = reminders = pending = 0
    if not os.path.exists(CSV_PATH):
        return total, notices, reminders, pending
    try:
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                total += 1
                nv = str(row.get("notice_sent",
                                  row.get("whatsapp_sent", ""))).strip().lower()
                rv = str(row.get("reminder_sent", "")).strip().lower()
                if nv == "yes":
                    notices += 1
                if rv == "yes":
                    reminders += 1
                if nv != "yes":
                    pending += 1
    except Exception:
        pass
    return total, notices, reminders, pending


# ─────────────────────────────────────────────────────────────────────────────
# Custom Button — Frame+Label approach so colours actually render on macOS.
# tk.Button ignores bg/fg on macOS with the Aqua theme; this does not.
# ─────────────────────────────────────────────────────────────────────────────
class _Btn(tk.Frame):
    def __init__(self, parent, text, command,
                 bg=BLUE, hov=BLUE_H, fg=TP,
                 fsize=12, ypad=10, **kw):
        super().__init__(parent, bg=bg, cursor="hand2", **kw)
        self._bg  = bg
        self._hov = hov
        self._dis = DIS
        self._cmd = command
        self._on  = True
        self._lbl = tk.Label(self, text=text, bg=bg, fg=fg,
                             font=(F, fsize, "bold"),
                             pady=ypad, cursor="hand2")
        self._lbl.pack(fill="both", expand=True)
        for w in (self, self._lbl):
            w.bind("<Button-1>", self._click)
            w.bind("<Enter>",    self._enter)
            w.bind("<Leave>",    self._leave)

    def _click(self, _=None):
        if self._on:
            self._cmd()

    def _enter(self, _=None):
        if self._on:
            self.config(bg=self._hov)
            self._lbl.config(bg=self._hov)

    def _leave(self, _=None):
        c = self._bg if self._on else self._dis
        self.config(bg=c)
        self._lbl.config(bg=c)

    def enable(self):
        self._on = True
        self.config(bg=self._bg, cursor="hand2")
        self._lbl.config(bg=self._bg, cursor="hand2")

    def disable(self):
        self._on = False
        self.config(bg=self._dis, cursor="arrow")
        self._lbl.config(bg=self._dis, cursor="arrow")


# ─────────────────────────────────────────────────────────────────────────────
# Application
# ─────────────────────────────────────────────────────────────────────────────
class App(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("Star Health Renewal Automation")
        self.resizable(False, False)
        self.configure(bg=SB_BG)

        self._running      = False
        self._stop_requested = False
        self._current_proc = None
        self._log_q        = queue.Queue()
        self._active_page  = None
        self._scroll_tgt   = None   # Canvas that owns the current mousewheel

        self.from_var = tk.StringVar(value=date.today().strftime("%Y-%m-%d"))
        self.to_var   = tk.StringVar(value=date.today().strftime("%Y-%m-%d"))

        # Single global mousewheel — route to whichever canvas is active
        self.bind_all("<MouseWheel>", self._on_mwheel)

        self._build_layout()
        self._show_page("Dashboard")

        self.update_idletasks()
        W, H = 1100, 680
        sw   = self.winfo_screenwidth()
        sh   = self.winfo_screenheight()
        self.geometry(f"{W}x{H}+{(sw-W)//2}+{(sh-H)//2}")

        self._poll_log()
        self._sched_stats()

    # ── Mousewheel router ─────────────────────────────────────────────────────
    def _on_mwheel(self, event):
        if self._scroll_tgt:
            d = int(-1 * (event.delta / 120))
            if d == 0:
                d = -1 if event.delta > 0 else 1
            self._scroll_tgt.yview_scroll(d, "units")

    # ── Layout skeleton ───────────────────────────────────────────────────────
    def _build_layout(self):
        root = tk.Frame(self, bg=SB_BG)
        root.pack(fill="both", expand=True)

        # Sidebar — fixed 220px
        self._sb = tk.Frame(root, bg=SB_BG, width=220)
        self._sb.pack(side="left", fill="y")
        self._sb.pack_propagate(False)
        self._build_sidebar()

        # Right column
        right = tk.Frame(root, bg=CB)
        right.pack(side="left", fill="both", expand=True)

        # Topbar
        tb = tk.Frame(right, bg=TB_BG, height=56)
        tb.pack(fill="x")
        tb.pack_propagate(False)
        self._build_topbar(tb)
        tk.Frame(right, bg=TB_BOR, height=1).pack(fill="x")

        # Content area
        self._ca = tk.Frame(right, bg=CB)
        self._ca.pack(fill="both", expand=True)

        # Build all three pages
        self._pages = {
            "Dashboard":    self._build_dashboard(self._ca),
            "Renewal Notices": self._build_csv_page(self._ca),
            "Settings":     self._build_settings_page(self._ca),
        }

    # ── Sidebar ───────────────────────────────────────────────────────────────
    def _build_sidebar(self):
        sb = self._sb

        # Logo
        logo = tk.Frame(sb, bg=SB_BG)
        logo.pack(fill="x", padx=20, pady=(24, 0))
        tk.Label(logo, text="⭐", font=(F, 26), fg=AMBER, bg=SB_BG).pack(anchor="w")
        tk.Label(logo, text="Star Health",
                 font=(F, 15, "bold"), fg=SB_FG, bg=SB_BG).pack(anchor="w", pady=(4, 0))
        tk.Label(logo, text="Renewal Automation",
                 font=(F, 10), fg=SB_MUT, bg=SB_BG).pack(anchor="w")

        tk.Frame(sb, bg=CBOR, height=1).pack(fill="x", padx=16, pady=20)

        # Nav
        self._nav_ws = {}
        for key, icon, label in [
            ("Dashboard",    "⊞", "Dashboard"),
            ("Renewal Notices", "☰", "Renewal Notices"),
            ("Settings",     "⚙", "Settings"),
        ]:
            self._nav_item(sb, key, icon, label)

        # TEST MODE badge at bottom
        if SAFE_TEST_MODE:
            tk.Frame(sb, bg=SB_BG).pack(fill="both", expand=True)
            badge = tk.Frame(sb, bg=AMB_BG,
                             highlightthickness=1, highlightbackground="#3d2800")
            badge.pack(fill="x", padx=14, pady=(0, 20))
            inn = tk.Frame(badge, bg=AMB_BG)
            inn.pack(fill="x", padx=12, pady=10)
            tk.Label(inn, text="● TEST MODE",
                     font=(F, 10, "bold"), fg=AMBER, bg=AMB_BG, anchor="w").pack(fill="x")
            tk.Label(inn, text=f"→ {TEST_NUMBER}",
                     font=(F, 9), fg="#b45309", bg=AMB_BG, anchor="w").pack(fill="x", pady=(2, 0))

    def _nav_item(self, parent, key, icon, label):
        outer = tk.Frame(parent, bg=SB_BG, cursor="hand2")
        outer.pack(fill="x", padx=8, pady=2)
        inner = tk.Frame(outer, bg=SB_BG)
        inner.pack(fill="x", padx=12, pady=10)
        icon_l = tk.Label(inner, text=icon, font=(F, 13),
                          fg=SB_MUT, bg=SB_BG, width=2, anchor="w")
        icon_l.pack(side="left")
        text_l = tk.Label(inner, text=label, font=(F, 12),
                          fg=SB_MUT, bg=SB_BG, anchor="w")
        text_l.pack(side="left", padx=(6, 0))
        self._nav_ws[key] = (outer, inner, icon_l, text_l)

        def click(_): self._show_page(key)
        def enter(_):
            if self._active_page != key:
                for w in (outer, inner, icon_l, text_l): w.config(bg=SB_HOV)
        def leave(_):
            if self._active_page != key:
                for w in (outer, inner, icon_l, text_l): w.config(bg=SB_BG)

        for w in (outer, inner, icon_l, text_l):
            w.bind("<Button-1>", click)
            w.bind("<Enter>",    enter)
            w.bind("<Leave>",    leave)

    def _set_nav(self, active_key):
        for key, (outer, inner, icon_l, text_l) in self._nav_ws.items():
            if key == active_key:
                bg, fg = SB_ACT, SB_FG
            else:
                bg, fg = SB_BG, SB_MUT
            for w in (outer, inner): w.config(bg=bg)
            icon_l.config(bg=bg, fg=fg)
            text_l.config(bg=bg, fg=fg)

    # ── Topbar ────────────────────────────────────────────────────────────────
    def _build_topbar(self, parent):
        self._title_lbl = tk.Label(parent, text="",
                                   font=(F, 18, "bold"),
                                   fg=TP, bg=TB_BG, padx=24, anchor="w")
        self._title_lbl.pack(side="left", fill="y")

        if SAFE_TEST_MODE:
            pill = tk.Frame(parent, bg="#451a03",
                            highlightthickness=1, highlightbackground="#78350f")
            pill.pack(side="right", padx=20, pady=12)
            tk.Label(pill,
                     text=f"● TEST MODE — all messages → {TEST_NUMBER}",
                     font=(F, 10, "bold"), fg=AMBER,
                     bg="#451a03", padx=12, pady=6).pack()

    # ── Page switcher ─────────────────────────────────────────────────────────
    def _show_page(self, name):
        self._active_page = name
        self._title_lbl.config(text=name)
        self._set_nav(name)
        self._scroll_tgt = None

        for p in self._pages.values():
            p.pack_forget()
        self._pages[name].pack(fill="both", expand=True)

        if name == "Dashboard":
            self._scroll_tgt = self._dash_canvas
            self._refresh_stats()
        elif name == "Renewal Notices":
            self._load_csv_table()
        elif name == "Settings":
            self._scroll_tgt = self._set_canvas
            self._load_settings()

    # ─────────────────────────────────────────────────────────────────────────
    # DASHBOARD
    # ─────────────────────────────────────────────────────────────────────────
    def _build_dashboard(self, parent):
        outer = tk.Frame(parent, bg=CB)

        # Scrollable inner canvas
        canvas = tk.Canvas(outer, bg=CB, highlightthickness=0)
        vsb    = tk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self._dash_canvas = canvas

        body = tk.Frame(canvas, bg=CB)
        bw   = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>",
                  lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(bw, width=e.width))

        P = dict(padx=28)

        # ── Stats row ─────────────────────────────────────────────────────────
        tk.Label(body, text="THIS MONTH",
                 font=(F, 11, "bold"), fg=TM, bg=CB, anchor="w"
                 ).pack(fill="x", pady=(24, 10), **P)

        sr = tk.Frame(body, bg=CB)
        sr.pack(fill="x", **P)
        self._slbls = {}
        for i, (k, lbl, col) in enumerate([
            ("total",     "Total",          S_TOT),
            ("notices",   "Notices sent",   S_NOT),
            ("reminders", "Reminders sent", S_REM),
            ("pending",   "Pending",        S_PEN),
        ]):
            sc = tk.Frame(sr, bg=CARD,
                          highlightthickness=1, highlightbackground=CBOR)
            sc.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            si = tk.Frame(sc, bg=CARD)
            si.pack(fill="both", expand=True, padx=16, pady=14)
            tk.Label(si, text=lbl, font=(F, 11), fg=TM, bg=CARD, anchor="w").pack(fill="x")
            nl = tk.Label(si, text="—", font=(F, 32, "bold"),
                          fg=col, bg=CARD, anchor="w")
            nl.pack(fill="x", pady=(4, 0))
            self._slbls[k] = nl
        for i in range(4):
            sr.grid_columnconfigure(i, weight=1, uniform="s")

        # ── Renewal Period ────────────────────────────────────────────────────
        tk.Label(body, text="RENEWAL PERIOD",
                 font=(F, 11, "bold"), fg=TM, bg=CB, anchor="w"
                 ).pack(fill="x", pady=(28, 10), **P)

        pc = tk.Frame(body, bg=CARD,
                      highlightthickness=1, highlightbackground=CBOR)
        pc.pack(fill="x", **P)
        pi = tk.Frame(pc, bg=CARD)
        pi.pack(fill="x", padx=20, pady=18)

        dr = tk.Frame(pi, bg=CARD)
        dr.pack(fill="x")
        self._date_field(dr, "From date", self.from_var).pack(
            side="left", expand=True, fill="x", padx=(0, 14))
        self._date_field(dr, "To date", self.to_var).pack(
            side="left", expand=True, fill="x")
        tk.Label(pi, text="Format: YYYY-MM-DD  (e.g. 2026-06-01)",
                 font=(F, 10), fg=TM, bg=CARD, anchor="w").pack(fill="x", pady=(8, 0))

        # ── Run Workflow ──────────────────────────────────────────────────────
        rw_hdr = tk.Frame(body, bg=CB)
        rw_hdr.pack(fill="x", pady=(28, 10), **P)
        tk.Label(rw_hdr, text="RUN WORKFLOW",
                 font=(F, 11, "bold"), fg=TM, bg=CB, anchor="w"
                 ).pack(side="left")
        
        self.btn_stop = _Btn(rw_hdr, text="🛑 Stop Execution", command=self._stop_run,
                             bg="#dc2626", hov="#b91c1c", fsize=10, ypad=6)
        self.btn_stop.pack(side="right")
        self.btn_stop.disable()

        wr = tk.Frame(body, bg=CB)
        wr.pack(fill="x", **P)

        # Notice card
        lc = tk.Frame(wr, bg=CARD, highlightthickness=1, highlightbackground=CBOR)
        lc.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.btn_notice = self._wf_card(
            lc,
            badge_text="STEP 1 · ONCE A MONTH",
            badge_bg="#172554", badge_fg="#93c5fd",
            title="Send Renewal Notices",
            desc=("Scrapes the portal, downloads PDFs, and sends each customer "
                  "their renewal notice with PDF attached."),
            btn_text="Send Renewal Notices",
            btn_bg=BLUE, btn_h=BLUE_H,
            cmd=self._run_notice,
        )

        # Reminder card
        rc = tk.Frame(wr, bg=CARD, highlightthickness=1, highlightbackground=CBOR)
        rc.grid(row=0, column=1, sticky="nsew")
        self.btn_reminder = self._wf_card(
            rc,
            badge_text="STEP 2 · ~15 DAYS LATER",
            badge_bg="#052e16", badge_fg="#86efac",
            title="Send Reminders",
            desc=("Re-checks the portal for unpaid policies and sends a text-only "
                  "reminder to customers who haven't renewed."),
            btn_text="Send Reminders",
            btn_bg=GREEN, btn_h=GREEN_H,
            cmd=self._run_reminder,
        )
        wr.grid_columnconfigure(0, weight=1, uniform="wf")
        wr.grid_columnconfigure(1, weight=1, uniform="wf")

        # ── Live Log ──────────────────────────────────────────────────────────
        tk.Label(body, text="LIVE LOG",
                 font=(F, 11, "bold"), fg=TM, bg=CB, anchor="w"
                 ).pack(fill="x", pady=(28, 10), **P)

        lw = tk.Frame(body, bg=LB,
                      highlightthickness=1, highlightbackground=CBOR)
        lw.pack(fill="x", **P, pady=(0, 28))

        # Header bar
        lhdr = tk.Frame(lw, bg=LH)
        lhdr.pack(fill="x")
        tk.Label(lhdr, text=">_  Output Console",
                 font=(FM, 10), fg="#8b949e", bg=LH, padx=14, pady=10).pack(side="left")
        clr = tk.Label(lhdr, text="Clear",
                       font=(F, 9), fg="#8b949e", bg=LH, cursor="hand2", padx=14, pady=10)
        clr.pack(side="right")
        clr.bind("<Button-1>", lambda e: self._clear_log())
        clr.bind("<Enter>",    lambda e: clr.config(fg=S_NOT))
        clr.bind("<Leave>",    lambda e: clr.config(fg="#8b949e"))

        # Text area
        lt = tk.Frame(lw, bg=LB)
        lt.pack(fill="both", expand=True)
        self._log = tk.Text(lt, bg=LB, fg=L_DM, font=(FM, 11), wrap="word",
                            bd=0, padx=14, pady=10, height=10,
                            state="disabled", cursor="arrow")
        lsb = tk.Scrollbar(lt, command=self._log.yview)
        self._log.configure(yscrollcommand=lsb.set)
        lsb.pack(side="right", fill="y")
        self._log.pack(fill="both", expand=True)
        self._log.tag_config("ok",   foreground=L_OK)
        self._log.tag_config("warn", foreground=L_WN)
        self._log.tag_config("err",  foreground=L_ER)
        self._log.tag_config("dim",  foreground=L_DM)

        self._log_append("Ready — pick a date range and click a workflow button.", "dim")
        return outer

    def _date_field(self, parent, label, var):
        f = tk.Frame(parent, bg=CARD)
        tk.Label(f, text=label, font=(F, 11), fg=TM, bg=CARD, anchor="w"
                 ).pack(fill="x", pady=(0, 4))
        tk.Entry(f, textvariable=var, font=(F, 14), fg=TP, bg="#21262d",
                 relief="flat", bd=0, insertbackground=TP,
                 highlightthickness=1, highlightbackground=CBOR,
                 highlightcolor=BLUE).pack(fill="x", ipady=8)
        return f

    def _wf_card(self, card, badge_text, badge_bg, badge_fg,
                 title, desc, btn_text, btn_bg, btn_h, cmd):
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=16, pady=16)

        # Badge pill
        bp = tk.Frame(inner, bg=badge_bg)
        bp.pack(anchor="w", pady=(0, 10))
        tk.Label(bp, text=badge_text, font=(F, 10, "bold"),
                 fg=badge_fg, bg=badge_bg, padx=8, pady=3).pack()

        tk.Label(inner, text=title, font=(F, 14, "bold"),
                 fg=TP, bg=CARD, anchor="w").pack(fill="x")
        tk.Label(inner, text=desc, font=(F, 12), fg=TM, bg=CARD,
                 anchor="nw", wraplength=340, justify="left"
                 ).pack(fill="x", pady=(6, 16))

        btn = _Btn(inner, text=btn_text, command=cmd,
                   bg=btn_bg, hov=btn_h, fsize=12, ypad=10)
        btn.pack(fill="x")
        return btn

    # ── Stats ─────────────────────────────────────────────────────────────────
    def _refresh_stats(self):
        t, n, r, p = _compute_stats()
        self._slbls["total"    ].config(text=str(t) if t else "—")
        self._slbls["notices"  ].config(text=str(n) if t else "—")
        self._slbls["reminders"].config(text=str(r) if t else "—")
        self._slbls["pending"  ].config(text=str(p) if t else "—")

    def _sched_stats(self):
        self._refresh_stats()
        self.after(30_000, self._sched_stats)

    # ── Log ───────────────────────────────────────────────────────────────────
    def _log_append(self, msg, tag="dim"):
        ts = datetime.now().strftime("%H:%M:%S")
        self._log.config(state="normal")
        self._log.insert("end", f"[{ts}]  {msg}\n", tag)
        self._log.see("end")
        self._log.config(state="disabled")

    def _clear_log(self):
        self._log.config(state="normal")
        self._log.delete("1.0", "end")
        self._log.config(state="disabled")

    def _tag_for(self, line):
        ll = line.lower()
        if any(w in ll for w in ("✓", "done", "sent", "saved", "success", "✅")):
            return "ok"
        if any(w in ll for w in ("⚠", "warn", "retry", "skip", "~")):
            return "warn"
        if any(w in ll for w in ("❌", "error", "fail", "exception")):
            return "err"
        return "dim"

    def _poll_log(self):
        try:
            while True:
                msg, tag = self._log_q.get_nowait()
                if msg == "__DONE__":
                    self._on_done()
                else:
                    self._log_append(msg, tag)
        except queue.Empty:
            pass
        self.after(100, self._poll_log)

    # ── Automation ────────────────────────────────────────────────────────────
    def _get_dates(self):
        fd = self.from_var.get().strip()
        td = self.to_var.get().strip()
        if not fd or not td:
            messagebox.showwarning("Date required", "Please enter both From and To dates.")
            return None, None
        for lbl, val in (("From", fd), ("To", td)):
            try:
                datetime.strptime(val, "%Y-%m-%d")
            except ValueError:
                messagebox.showwarning("Invalid date",
                    f"{lbl} date '{val}' is not YYYY-MM-DD.\nExample: 2026-06-18")
                return None, None
        if fd > td:
            messagebox.showwarning("Invalid range",
                f"'From' ({fd}) must be on or before 'To' ({td}).")
            return None, None
        return fd, td

    def _run_notice(self):
        if self._running:
            return
        fd, td = self._get_dates()
        if fd:
            self._start_run("notice", fd, td)

    def _run_reminder(self):
        if self._running:
            return
        fd, td = self._get_dates()
        if fd:
            self._start_run("reminder", fd, td)

    def _start_run(self, mode, fd, td):
        self._running = True
        self._stop_requested = False
        self.btn_notice.disable()
        self.btn_reminder.disable()
        self.btn_stop.enable()

        env = os.environ.copy()
        env.update({"RENEWAL_MODE": mode, "RENEWAL_FROM": fd, "RENEWAL_TO": td})

        label = "Send Renewal Notices" if mode == "notice" else "Send Reminders"
        self._log_q.put((f"=== {label}: {fd} → {td} ===", "dim"))

        # Event used to hand control back to the worker after the dialog closes
        self._confirm_event   = threading.Event()
        self._confirm_proceed = False          # True = user clicked Proceed
        self._selected_policies = []          # policy_nos the user kept ticked

        def worker():
            self._log_q.put(("▶ Phase 1: Scraping Star Health portal…", "dim"))
            p1_ok = self._run_script(PHASE1_SCRIPT, env)

            if self._stop_requested:
                self._log_q.put(("🛑 Automation stopped by user.", "err"))
                self._log_q.put(("__DONE__", "sys"))
                return

            # Read scraped rows
            rows = []
            if os.path.exists(CSV_PATH):
                try:
                    with open(CSV_PATH, newline="", encoding="utf-8") as f:
                        rows = list(csv.DictReader(f))
                except Exception:
                    pass

            if not rows:
                self._log_q.put(("❌ No customer data scraped — nothing to send.", "err"))
                self._log_q.put(("__DONE__", "sys"))
                return

            if not p1_ok:
                self._log_q.put(("⚠  Phase 1 had errors — proceeding to confirmation.", "warn"))

            # Ask UI thread to show the confirmation dialog, then wait
            self._log_q.put((f"✅ Scraping done — {len(rows)} customer(s) found. Opening confirmation…", "ok"))
            self._confirm_event.clear()
            self._confirm_rows = rows
            self.after(0, self._show_confirm_dialog)   # run on main thread
            self._confirm_event.wait()                 # block worker until user responds

            if self._stop_requested or not self._confirm_proceed:
                self._log_q.put(("🚫 Send cancelled — no messages sent.", "warn"))
                self._log_q.put(("__DONE__", "sys"))
                return

            # Write selected policies to a temp env var for Phase 2
            selected_env = env.copy()
            if self._selected_policies:
                selected_env["SELECTED_POLICIES"] = ",".join(self._selected_policies)
                self._log_q.put(
                    (f"▶ Phase 2: Sending to {len(self._selected_policies)} selected customer(s)…", "dim"))
            else:
                self._log_q.put(("▶ Phase 2: Sending WhatsApp messages…", "dim"))

            p2_ok = self._run_script(PHASE2_SCRIPT, selected_env)

            if self._stop_requested:
                self._log_q.put(("🛑 Automation stopped by user.", "err"))
                self._log_q.put(("__DONE__", "sys"))
                return

            tag = "ok" if p2_ok else "err"
            msg = f"✅ {label} — all done." if p2_ok else f"❌ {label} — Phase 2 stopped early."
            self._log_q.put((msg, tag))
            self._log_q.put(("__DONE__", "sys"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_script(self, path, env):
        if not os.path.exists(path):
            self._log_q.put((f"Cannot find {os.path.basename(path)}", "err"))
            return False
        try:
            self._current_proc = subprocess.Popen(
                [sys.executable, path],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, env=env, cwd=BASE_DIR,
            )
            for line in self._current_proc.stdout:
                line = line.rstrip()
                if line:
                    self._log_q.put((line, self._tag_for(line)))
            self._current_proc.wait()
            ret = self._current_proc.returncode
            self._current_proc = None
            return ret == 0
        except Exception as ex:
            self._current_proc = None
            if not self._stop_requested:
                self._log_q.put((f"Error: {ex}", "err"))
            return False

    def _stop_run(self):
        if not self._running: return
        self._stop_requested = True
        self.btn_stop.disable()
        self._log_q.put(("Stopping automation, please wait...", "warn"))
        if self._current_proc:
            try:
                self._current_proc.terminate()
            except Exception:
                pass
        # Unblock the worker thread if it's waiting at the confirm dialog
        if hasattr(self, "_confirm_event"):
            self._confirm_proceed = False
            self._confirm_event.set()

    def _on_done(self):
        self._running = False
        self._current_proc = None
        self.btn_notice.enable()
        self.btn_reminder.enable()
        self.btn_stop.disable()
        self._refresh_stats()
        self._load_csv_table()

    # ── Confirmation dialog ───────────────────────────────────────────────────
    def _show_confirm_dialog(self):
        """Modal popup shown after Phase 1 — user selects which customers to send to."""
        rows = getattr(self, "_confirm_rows", [])
        if not rows:
            self._confirm_proceed = False
            self._confirm_event.set()
            return

        dlg = tk.Toplevel(self)
        dlg.title("Confirm — Select Customers to Send")
        dlg.configure(bg=CB)
        dlg.resizable(False, False)
        dlg.grab_set()   # make it modal
        dlg.protocol("WM_DELETE_WINDOW", lambda: None)  # block X button

        # ── Header ────────────────────────────────────────────────────────────
        hdr = tk.Frame(dlg, bg="#161b22",
                       highlightthickness=1, highlightbackground="#30363d")
        hdr.pack(fill="x")
        hi = tk.Frame(hdr, bg="#161b22")
        hi.pack(fill="x", padx=24, pady=16)
        tk.Label(hi, text="📋  Confirm Customers to Send",
                 font=(F, 15, "bold"), fg=TP, bg="#161b22", anchor="w").pack(fill="x")
        tk.Label(hi,
                 text=(f"{len(rows)} customer(s) scraped. "
                       "Tick the ones you want to send to, then click Proceed."),
                 font=(F, 11), fg=TM, bg="#161b22", anchor="w").pack(fill="x", pady=(4, 0))

        # ── Select-All row ────────────────────────────────────────────────────
        sa_row = tk.Frame(dlg, bg=CB)
        sa_row.pack(fill="x", padx=24, pady=(14, 4))
        all_var = tk.BooleanVar(value=True)

        chk_vars = []   # (BooleanVar, policy_no, row_dict)

        def toggle_all():
            v = all_var.get()
            for cv, _, _ in chk_vars:
                cv.set(v)
            _update_count()

        sa_chk = tk.Checkbutton(
            sa_row, text="  Select All",
            variable=all_var, command=toggle_all,
            font=(F, 12, "bold"), fg=TP, bg=CB,
            activeforeground=TP, activebackground=CB,
            selectcolor="#1f3a5f", cursor="hand2")
        sa_chk.pack(side="left")

        count_lbl = tk.Label(sa_row, text="",
                             font=(F, 11), fg=TM, bg=CB, anchor="e")
        count_lbl.pack(side="right")

        def _update_count():
            n = sum(1 for cv, _, _ in chk_vars if cv.get())
            count_lbl.config(text=f"{n} of {len(rows)} selected")
            # Sync the Select-All checkbox state
            if n == len(rows):
                all_var.set(True)
            elif n == 0:
                all_var.set(False)

        # ── Scrollable customer list ──────────────────────────────────────────
        sep = tk.Frame(dlg, bg="#30363d", height=1)
        sep.pack(fill="x", padx=0)

        list_frame = tk.Frame(dlg, bg=CB)
        list_frame.pack(fill="both", expand=True, padx=0)

        canvas = tk.Canvas(list_frame, bg=CB, highlightthickness=0,
                           width=640, height=min(360, len(rows) * 54 + 10))
        vsb = tk.Scrollbar(list_frame, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(canvas, bg=CB)
        cw_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(cw_id, width=e.width))
        canvas.bind("<MouseWheel>",
                    lambda e: canvas.yview_scroll(
                        int(-1*(e.delta/120)) or (-1 if e.delta>0 else 1), "units"))

        for i, row in enumerate(rows):
            bg = TR_ODD if i % 2 == 0 else TR_EVN
            cv = tk.BooleanVar(value=True)
            chk_vars.append((cv, row.get("policy_no", ""), row))

            rf = tk.Frame(inner, bg=bg)
            rf.pack(fill="x")

            # Checkbox
            chk = tk.Checkbutton(
                rf, variable=cv,
                command=_update_count,
                bg=bg, activebackground=bg,
                selectcolor="#1f3a5f", cursor="hand2")
            chk.pack(side="left", padx=(16, 4), pady=10)

            # Info labels
            info = tk.Frame(rf, bg=bg)
            info.pack(side="left", fill="x", expand=True, pady=6)

            name = row.get("name", "—") or "—"
            policy = row.get("policy_no", "")
            expiry = row.get("expiry_date", "")
            mobile = row.get("mobile", "") or "No mobile"
            product = row.get("product_type", "") or ""

            tk.Label(info, text=name,
                     font=(F, 12, "bold"), fg=TP, bg=bg, anchor="w").pack(fill="x")
            tk.Label(info,
                     text=f"{policy}  ·  Expiry: {expiry}  ·  📞 {mobile}"
                          + (f"  ·  {product}" if product else ""),
                     font=(F, 10), fg=TM, bg=bg, anchor="w").pack(fill="x")

        _update_count()

        # ── Footer buttons ────────────────────────────────────────────────────
        sep2 = tk.Frame(dlg, bg="#30363d", height=1)
        sep2.pack(fill="x")

        btn_row = tk.Frame(dlg, bg="#161b22")
        btn_row.pack(fill="x", padx=24, pady=16)

        def on_cancel():
            self._confirm_proceed = False
            self._selected_policies = []
            dlg.destroy()
            self._confirm_event.set()

        def on_proceed():
            selected = [pno for cv, pno, _ in chk_vars if cv.get()]
            if not selected:
                tk.messagebox.showwarning(
                    "No selection",
                    "Please select at least one customer to send to.",
                    parent=dlg)
                return
            self._selected_policies = selected
            self._confirm_proceed = True
            dlg.destroy()
            self._confirm_event.set()

        cancel_btn = _Btn(btn_row, text="✕  Cancel — Don't Send",
                          command=on_cancel,
                          bg="#374151", hov="#4b5563", fsize=12, ypad=10)
        cancel_btn.pack(side="left", ipadx=10)

        proceed_btn = _Btn(btn_row, text="✅  Proceed — Send Messages",
                           command=on_proceed,
                           bg=GREEN, hov=GREEN_H, fsize=12, ypad=10)
        proceed_btn.pack(side="right", ipadx=10)

        # Centre dialog on screen
        dlg.update_idletasks()
        W, H = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        dlg.geometry(f"{max(W,680)}x{max(H,400)}+{(sw-max(W,680))//2}+{(sh-max(H,400))//2}")

    # ─────────────────────────────────────────────────────────────────────────
    # RENEWALS CSV PAGE
    # ─────────────────────────────────────────────────────────────────────────
    def _build_csv_page(self, parent):
        outer = tk.Frame(parent, bg=CB)

        # Toolbar
        tb = tk.Frame(outer, bg=CB)
        tb.pack(fill="x", padx=28, pady=(20, 12))

        self._csv_cnt = tk.StringVar(value="")
        tk.Label(tb, textvariable=self._csv_cnt,
                 font=(F, 13), fg=TM, bg=CB, anchor="w").pack(side="left")

        # "Open PDFs Folder" link-style label
        pdf_lbl = tk.Label(tb, text="📂  Open PDFs",
                           bg="#1e1e1e", fg="#3b82f6", font=(F, 12), cursor="hand2")
        pdf_lbl.pack(side="right", padx=(0,15))
        pdf_lbl.bind("<Button-1>", lambda e: subprocess.Popen(["open", DOWNLOADS_DIR]))

        # "Open in Finder" (CSV) link-style label
        ol = tk.Label(tb, text="📂  Open CSV",
                      bg="#1e1e1e", fg="#3b82f6", font=(F, 12), cursor="hand2")
        ol.pack(side="right", padx=(0,15))
        ol.bind("<Button-1>", lambda e: subprocess.Popen(["open", "-R", CSV_PATH]))
        ol.bind("<Enter>",    lambda e: ol.config(fg="#93c5fd"))
        ol.bind("<Leave>",    lambda e: ol.config(fg=S_NOT))

        rb = _Btn(tb, text="⟳  Refresh", command=self._load_csv_table,
                  bg=BLUE, hov=BLUE_H, fsize=11, ypad=6)
        rb.pack(side="right", ipadx=14)

        # Table
        tw = tk.Frame(outer, bg=CARD,
                      highlightthickness=1, highlightbackground=CBOR)
        tw.pack(fill="both", expand=True, padx=28, pady=(0, 28))

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("D.Treeview",
                         background=TR_ODD, foreground=TP,
                         fieldbackground=TR_ODD, rowheight=34,
                         font=(F, 11), borderwidth=0)
        style.configure("D.Treeview.Heading",
                         background=TH_BG, foreground=TH_FG,
                         font=(F, 11, "bold"), relief="flat", padding=(8, 6))
        style.map("D.Treeview",
                  background=[("selected", TR_SEL)],
                  foreground=[("selected", TP)])
        style.map("D.Treeview.Heading",
                  background=[("active", "#374151")])

        cols = ("name", "policy_no", "expiry_date", "mobile",
                "premium", "notice_sent", "reminder_sent")
        col_h = {"name": "Name", "policy_no": "Policy No.",
                 "expiry_date": "Expiry Date", "mobile": "Mobile",
                 "premium": "Premium", "notice_sent": "Notice",
                 "reminder_sent": "Reminder"}
        col_w = {"name": 160, "policy_no": 155, "expiry_date": 100,
                 "mobile": 110, "premium": 90, "notice_sent": 70,
                 "reminder_sent": 80}

        self._tree = ttk.Treeview(tw, columns=cols, show="headings",
                                   style="D.Treeview", selectmode="browse")
        for c in cols:
            self._tree.heading(c, text=col_h[c])
            self._tree.column(c, width=col_w[c], minwidth=50,
                              anchor="w", stretch=True)
        self._tree.tag_configure("odd",  background=TR_ODD)
        self._tree.tag_configure("even", background=TR_EVN)

        hsb = ttk.Scrollbar(tw, orient="horizontal", command=self._tree.xview)
        vsb = ttk.Scrollbar(tw, orient="vertical",   command=self._tree.yview)
        self._tree.configure(xscrollcommand=hsb.set, yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self._tree.pack(fill="both", expand=True)

        # Treeview has its own scroll; don't route global mousewheel here
        self._tree.bind("<MouseWheel>",
            lambda e: self._tree.yview_scroll(
                int(-1 * (e.delta / 120)) or (-1 if e.delta > 0 else 1), "units"))

        return outer

    def _load_csv_table(self):
        for row in self._tree.get_children():
            self._tree.delete(row)

        if not os.path.exists(CSV_PATH):
            self._csv_cnt.set("renewals.csv not found — run Step 1 first.")
            return

        try:
            with open(CSV_PATH, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception as e:
            self._csv_cnt.set(f"Error reading CSV: {e}")
            return

        for i, row in enumerate(rows):
            tag = "odd" if i % 2 == 0 else "even"
            vals = (
                row.get("name", ""),
                row.get("policy_no", ""),
                row.get("expiry_date", ""),
                row.get("mobile", ""),
                row.get("premium", ""),
                row.get("notice_sent", ""),
                row.get("reminder_sent", ""),
            )
            self._tree.insert("", "end", values=vals, tags=(tag,))

        n = len(rows)
        self._csv_cnt.set(f"{n} customer{'s' if n != 1 else ''} in renewals.csv")

    # ─────────────────────────────────────────────────────────────────────────
    # SETTINGS PAGE
    # ─────────────────────────────────────────────────────────────────────────
    def _build_settings_page(self, parent):
        outer = tk.Frame(parent, bg=CB)

        canvas = tk.Canvas(outer, bg=CB, highlightthickness=0)
        vsb    = tk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self._set_canvas = canvas

        body = tk.Frame(canvas, bg=CB)
        bw   = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>",
                  lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(bw, width=e.width))

        P = dict(padx=28)
        self._svars = {}    # key → StringVar (simple fields)
        self._tmpls = {}    # key → Text widget (multiline templates)

        def section(title, desc=""):
            tk.Label(body, text=title, font=(F, 13, "bold"),
                     fg=TP, bg=CB, anchor="w").pack(fill="x", pady=(28, 2), **P)
            if desc:
                tk.Label(body, text=desc, font=(F, 10), fg=TM, bg=CB,
                         anchor="w", wraplength=700, justify="left"
                         ).pack(fill="x", pady=(0, 6), **P)
            tk.Frame(body, bg=CBOR, height=1).pack(fill="x", padx=28, pady=(0, 10))

        def row_txt(key, label, hint=""):
            card = tk.Frame(body, bg=CARD,
                            highlightthickness=1, highlightbackground=CBOR)
            card.pack(fill="x", **P, pady=(0, 10))
            inn = tk.Frame(card, bg=CARD)
            inn.pack(fill="x", padx=20, pady=14)
            tk.Label(inn, text=label, font=(F, 12, "bold"),
                     fg=TP, bg=CARD, anchor="w").pack(fill="x")
            if hint:
                tk.Label(inn, text=hint, font=(F, 10), fg=TM,
                         bg=CARD, anchor="w", wraplength=680).pack(fill="x", pady=(2, 6))
            var = tk.StringVar()
            self._svars[key] = var
            tk.Entry(inn, textvariable=var, font=(F, 13), fg=TP, bg="#21262d",
                     relief="flat", bd=0, insertbackground=TP,
                     highlightthickness=1, highlightbackground=CBOR,
                     highlightcolor=BLUE).pack(fill="x", ipady=8, pady=(4, 0))

        def row_bool(key, label, hint=""):
            card = tk.Frame(body, bg=CARD,
                            highlightthickness=1, highlightbackground=CBOR)
            card.pack(fill="x", **P, pady=(0, 10))
            inn = tk.Frame(card, bg=CARD)
            inn.pack(fill="x", padx=20, pady=14)
            tk.Label(inn, text=label, font=(F, 12, "bold"),
                     fg=TP, bg=CARD, anchor="w").pack(fill="x")
            if hint:
                tk.Label(inn, text=hint, font=(F, 10), fg=TM,
                         bg=CARD, anchor="w", wraplength=680).pack(fill="x", pady=(2, 6))
            var = tk.StringVar(value="False")
            self._svars[key] = var
            tf = tk.Frame(inn, bg=CARD)
            tf.pack(anchor="w", pady=(6, 0))

            def refresh(*_):
                v = var.get() == "True"
                on_b.config(bg=AMBER    if v  else "#21262d",
                            fg=TP       if v  else TM,
                            activebackground=AMBER if v else "#21262d",
                            activeforeground=TP)
                off_b.config(bg="#dc2626" if not v else "#21262d",
                             fg=TP        if not v else TM,
                             activebackground="#dc2626" if not v else "#21262d",
                             activeforeground=TP)

            on_b  = tk.Button(tf, text="  True  ", font=(F, 11, "bold"),
                              relief="flat", bd=1, padx=12, pady=5, cursor="hand2",
                              command=lambda: [var.set("True"), refresh()])
            off_b = tk.Button(tf, text="  False  ", font=(F, 11, "bold"),
                              relief="flat", bd=1, padx=12, pady=5, cursor="hand2",
                              command=lambda: [var.set("False"), refresh()])
            on_b.pack(side="left",  padx=(0, 6))
            off_b.pack(side="left")
            var.trace_add("write", refresh)

        def row_multi(key, label, hint=""):
            card = tk.Frame(body, bg=CARD,
                            highlightthickness=1, highlightbackground=CBOR)
            card.pack(fill="x", **P, pady=(0, 10))
            inn = tk.Frame(card, bg=CARD)
            inn.pack(fill="x", padx=20, pady=14)
            tk.Label(inn, text=label, font=(F, 12, "bold"),
                     fg=TP, bg=CARD, anchor="w").pack(fill="x")
            if hint:
                tk.Label(inn, text=hint, font=(F, 10), fg=TM,
                         bg=CARD, anchor="w", wraplength=680).pack(fill="x", pady=(2, 6))
            tw = tk.Text(inn, font=(FM, 11), fg=TP, bg="#21262d",
                         relief="flat", bd=0, insertbackground=TP,
                         highlightthickness=1, highlightbackground=CBOR,
                         highlightcolor=BLUE, height=8, padx=10, pady=8, wrap="word")
            tw.pack(fill="x", pady=(4, 0))
            self._tmpls[key] = tw

        section("🔒 Safe Testing",
                "While TEST MODE is on, every WhatsApp message is redirected to "
                "your test number — no real customers are contacted.")
        row_bool("SAFE_TEST_MODE", "Safe Test Mode",
                 "True = all messages go to TEST_NUMBER only. Set False before going live.")
        row_txt("TEST_NUMBER", "Test Phone Number",
                "With country code, no + or spaces (e.g. 9876543210).")

        section("🌐 Chrome Profile",
                "The Chrome profile already logged into the Star Health portal and WhatsApp Web.")
        row_txt("PROFILE_DIR", "Profile Directory",
                "e.g. Default, Profile 1, Profile 9")

        section("📞 Advisor Details",
                "Shown in the footer of every WhatsApp message sent to customers.")
        row_txt("ADVISOR_PHONE", "Advisor Phone Number",
                "Displayed in the message signature (e.g. 9876543210).")

        section("💬 Message Templates",
                "Available placeholders: {name}, {policy_no}, {expiry_date}, {premium}")
        row_multi("WHATSAPP_MESSAGE", "Renewal Notice Message",
                  "Sent in Step 1 with PDF attachment.")
        row_multi("REMINDER_MESSAGE", "Reminder Message",
                  "Sent in Step 2 (~15 days later, text only, no PDF).")

        # Save row
        save_row = tk.Frame(body, bg=CB)
        save_row.pack(fill="x", **P, pady=(20, 36))

        self._save_status = tk.StringVar(value="")
        self._save_lbl = tk.Label(save_row, textvariable=self._save_status,
                                  font=(F, 11), fg=TM, bg=CB, anchor="w")
        self._save_lbl.pack(side="left")

        _Btn(save_row, text="💾  Save Settings", command=self._save_settings,
             bg=BLUE, hov=BLUE_H, fsize=13, ypad=11).pack(side="right", ipadx=20)

        return outer

    def _load_settings(self):
        for key, var in self._svars.items():
            raw = _cfg_read_raw(key)
            if key == "SAFE_TEST_MODE":
                var.set("True" if "True" in raw else "False")
            else:
                var.set(_cfg_clean(raw))
        for key, tw in self._tmpls.items():
            val = _read_multiline_template(key)
            tw.delete("1.0", "end")
            tw.insert("1.0", val)

    def _save_settings(self):
        errors = []
        for key, var in self._svars.items():
            val = var.get().strip()
            literal = val if key == "SAFE_TEST_MODE" else f'"{val}"'
            r = _cfg_write(key, literal)
            if r is not True:
                errors.append(f"{key}: {r}")

        if errors:
            self._save_status.set("⚠  " + "  |  ".join(errors))
            self._save_lbl.config(fg=L_ER)
        else:
            self._save_status.set("✓  Settings saved successfully")
            self._save_lbl.config(fg=L_OK)
            self.after(3000, lambda: self._save_status.set(""))


# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    App().mainloop()