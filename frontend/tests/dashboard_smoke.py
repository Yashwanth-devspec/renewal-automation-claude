"""After npm run build, run python tests/dashboard_smoke.py with Playwright Chromium.
All HTTP requests are intercepted. No service, personal data or credentials needed.
"""
import calendar
import os
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

FIXTURE_NOW = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)

dist = Path(__file__).resolve().parents[1] / "dist"
assert (dist / "index.html").is_file(), "Build the frontend first"
status = dict(
    running=False, phase=None, mode=None, progress=dict(done=0, total=0), last_event=None,
    csv=dict(total=2, notices=0, reminders=0, pending=2, sent=0, not_sent=0,
             run_label="Notice", scraped_at="", pending_mode="notice", pending_scraped_at="", version=1),
    safe_test_mode=True, test_number="test", screens={}, advisor=dict(id="demo", name="Demo"),
    connections=dict(portal=dict(state="logged_in"), whatsapp=dict(state="linked")),
    details_ready=True, checking=False, health=dict(overall="ok"),
    sync=dict(on=True, ok=True, last=FIXTURE_NOW.isoformat()), update=dict(current="demo"),
)
months = [dict(month=f"2026-{i:02}", label=calendar.month_name[i]+" 2026", total=i, notices_sent=0)
          for i in range(6, 13)]
rows = [dict(portal_seen_at="2026-12-19T03:00:00Z", name=name, policy_no=str(i), mobile=f"900000000{i}", premium="1200", preselected=True,
             expiry_date="20-12-2026", to_date="2026-12-20", product_type="Example", send_status="")
        for i, name in enumerate(["Asha", "Kiran"], 1)]
summary = dict(policies=50, due_7_days=2, due_30_days=10, renewed_30_days=5, lapsed_30_days=1)
data = {
    "/api/auth/status": dict(authenticated=True, user="demo", name="Demo", role="advisor", laptop=True),
    "/api/renewals/months": dict(months=months),
    "/api/renewals/monthly": dict(months=months, rows=rows, label="December 2026", month="2026-12"),
    "/api/customers/summary": summary, "/api/customers/due": dict(count=2),
    "/api/customers": dict(summary=summary, customers=[]), "/api/csv": dict(rows=rows),
    "/api/renewals/pending": dict(customers=rows, mode="notice", revision="first"),
    "/api/renewals/confirm-send": dict(error="List changed"),
    "/api/voice/candidates": dict(candidates=[dict(rows[0], whatsapp_reminder="Sent"), rows[1]], reminder_range=["2026-12-19","2026-12-25"], excluded=[
        dict(policy_no="3a", name="Older", reason="portal_old", portal_seen_at="2026-12-03T05:00:00Z", portal_age_days=16),
        dict(policy_no="3b", name="Missing", reason="portal_missing", portal_seen_at="2026-12-18T04:00:00Z", portal_age_days=1)]),
    "/api/voice/overview": dict(
        contact_workflow_version=1, worker_version=4, manual_calls=True, delayed_result_sec=600,
        last_scrape_at="2026-12-19T03:00:00Z",
        cost_per_minute_inr=3.9, reserve_per_call_inr=7.8,
        budget_inr=500, month_spend_inr=11.7, in_flight_spend_inr=7.8,
        sarvam_balance_inr=250.0, sarvam_balance_entered_inr=300.0, sarvam_balance_at="2026-12-19T01:00:00Z",
        call_back=[
            dict(id="cb1", mobile="9000000001", name="Asha", detail="Payment verification — Asha: transferred via PhonePe", created_at="2026-12-19T03:00:00Z", policy_no="1", product="Example Plan", to_date="2026-12-20", premium="1200", priority="urgent", followup_category="payment_verification", reported_action="Reported transfer to advisor (unverified)", next_action="Verify receipt and wait for portal renewal confirmation"),
            dict(id="cb2", mobile="9000000002", name="Kiran", detail="Payment assistance — Kiran: asked how to pay", created_at="2026-12-19T03:10:00Z", policy_no="2", product="Example Plan", to_date="2026-12-22", premium="2400", priority="normal", followup_category="payment_assistance", reported_action="Asked how to pay", next_action="Share payment guidance and mark Done"),
        ],
        todos=[],
        payments_due=[dict(policy_no="2", name="Kiran", mobile="9000000002", product="Example Plan", premium="2400", to_date="2026-12-22", promised_date="2026-12-20", after_expiry=0, source="call", said="Will transfer tomorrow", overdue=False, payment_route="advisor_transfer_planned")],
        insurer_claims=[dict(policy_no="9", name="Meera", mobile="9000000009", product="Example Plan", premium="4500", to_date="2026-12-23", call_placed_at="2026-12-19T03:30:00Z", call_summary="Paid Star Health directly", reported_action="Reported direct insurer payment (unverified)", next_action="Confirm via next portal scrape before marking renewed")],
        recent_calls=[dict(id="c1", kind="customer", name="Asha", placed_at="2026-12-19T04:00:00Z", connected=1, duration_sec=45, disposition="will_pay", summary="Promised today", language="kn", needs_review=0, try_no=1, cost_paise=390, cost_inr=3.9, cost_status="confirmed")],
        analytics=dict(period="2026-12", total_calls=1, connected_calls=1, avg_duration_sec=45, within_60s_pct=100, avg_cost_inr=3.9, test_calls_count=0, test_calls_spend_inr=0),
        rented_number_monthly_inr=59, test_mode=True,
    ),
    "/api/voice/batch": dict(batch=dict(id="b", state="stale", created_at="2026-12-19T03:00:00Z"), policies=[dict(rows[0], portal_skipped=True, cycle_attempts=0)]),
    "/api/voice/batches": dict(batches=[dict(batch=dict(id="b", state="stale", created_at="2026-12-19T03:00:00Z"), policies=[dict(rows[0], portal_skipped=True, cycle_attempts=0)])]),
    "/api/voice/upcoming": dict(upcoming=[]),
    "/api/sync": dict(on=True, status=dict(ok=True), computers=[], suggested=[]),
    "/api/sync/now": dict(status=dict(ok=True)), "/api/run-phase2": dict(status="started"),
    "/api/config": dict(SAFE_TEST_MODE=True), "/api/health/check": dict(status="started"),
}
writes, errors, failures = [], [], set()


def serve(route):
    request = route.request
    path = urllib.parse.urlparse(request.url).path
    if request.method != "GET":
        writes.append((path, request.post_data_json if request.post_data else None))
    if path in failures:
        return route.fulfill(status=503, json=dict(detail="Test failure"))
    if path.startswith("/api/"):
        return route.fulfill(json=data.get(path, dict(rows=[], groups=[], items=[])))
    file = (dist / (path[1:] or "index.html")).resolve()
    if file.is_relative_to(dist) and file.is_file():
        return route.fulfill(path=file)
    route.abort()


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
    p = browser.new_page(service_workers="block")
    p.set_default_timeout(4000)
    p.route("**/*", serve)
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.add_init_script("""
      localStorage.setItem('guideSeen','1')
      window.EventSource = class extends EventTarget {
        constructor(){super(); window.stream=this}
        close(){}
      }
    """)
    p.clock.install(time=FIXTURE_NOW)
    p.goto("http://dashboard.test/")
    p.wait_for_function("!!window.stream")

    def emit():
        p.evaluate("""s => stream.dispatchEvent(new MessageEvent('status', {data: JSON.stringify(s)}))""", status)

    def click(label):
        p.get_by_text(label, exact=True).first.click()

    def page(name):
        p.locator("aside nav").get_by_text(name, exact=True).click()
        expect(p.locator("h1")).to_have_text(name)

    expect(p.locator(".prepare-action")).to_be_disabled()
    emit()
    expect(p.locator(".prepare-action")).to_be_enabled()
    for width in [1440, 1280, 1065, 920, 768, 390, 320]:
        p.set_viewport_size(dict(width=width, height=820))
        assert p.locator(".main-content").evaluate("e => e.scrollWidth <= e.clientWidth"), width
    p.get_by_label("Open navigation").click()
    p.locator("dialog nav button").first.click()
    expect(p.locator("dialog")).not_to_be_visible()
    click("Review list")
    expect(p.get_by_label("Include Asha")).to_be_checked()
    assert p.locator(".review-overlay .success").bounding_box()["width"] < 320
    p.get_by_label("Close review").click()
    p.set_viewport_size(dict(width=1440, height=920))
    for preset in ["Next month", "Rest of month", "Next 7 days"]:
        click(preset)
    dates = p.locator(".date-big")
    assert dates.last.input_value() != dates.first.input_value()
    dates.first.fill("2099-12-01")
    expect(p.locator(".prepare-action")).to_be_disabled()
    click("Next 7 days")
    p.locator(".run-choice-grace").click()
    expect(dates).to_have_count(0)
    p.locator(".run-choice-reminder").click()
    p.locator(".prepare-action").click()
    click("Cancel")
    p.locator(".run-choice-notice").click()

    summary["policies"] = 63
    data["/api/customers/due"]["count"] = 5
    months[-1]["total"] = 29
    status["sync"]["last"] = (FIXTURE_NOW + timedelta(seconds=1)).isoformat()
    emit()
    expect(p.locator(".metric.all strong")).to_have_text("63")
    expect(p.locator(".plot b").last).to_have_text("29")
    expect(p.locator(".chip-info")).to_contain_text("5 in your book")
    failures.add("/api/customers/summary")
    click("Refresh")
    expect(p.get_by_text("Retry", exact=True)).to_be_visible()
    expect(p.locator(".metric.all strong")).to_have_text("63")
    failures.clear()
    click("Retry")
    expect(p.get_by_text("Retry", exact=True)).to_have_count(0)
    p.evaluate("stream.onerror()")
    expect(p.locator(".prepare-action")).to_be_disabled()
    summary["policies"] = 65
    p.evaluate("stream.onopen()")
    emit()
    expect(p.locator(".metric.all strong")).to_have_text("65")
    summary["policies"] = 66
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(p.locator(".metric.all strong")).to_have_text("66")
    summary["policies"] = 67
    p.clock.fast_forward(61000)
    expect(p.locator(".metric.all strong")).to_have_text("67")
    for label in ["PDFs (zip)", "Print Bundle", "Download CSV"]:
        with p.expect_download():
            click(label)
    for screen in ["portal", "whatsapp"]:
        p.get_by_label("Open "+screen+" screen").click()
        p.get_by_label("Close remote screen").click()
    click("PDF folder")
    click("Sync now")
    click("Check now")
    assert {"/api/open/pdfs", "/api/sync/now", "/api/health/check"} <= {w[0] for w in writes}
    click("Review list")
    search = p.get_by_label("Find WhatsApp recipient")
    search.fill("ash")
    expect(p.get_by_label("Include Asha")).to_be_visible()
    expect(p.get_by_label("Include Kiran")).to_have_count(0)
    expect(p.locator(".review-overlay .success")).to_be_disabled()
    click("Show all (2)")
    click("Deselect All")
    send = p.locator(".review-overlay .success")
    expect(send).to_be_disabled()
    click("Select All")
    p.get_by_label("Include Asha").uncheck()
    send.click()
    expect(p.get_by_text("List changed")).to_be_visible()
    assert writes[-1] == ("/api/renewals/confirm-send", dict(revision="first", excluded=["1"]))
    assert not any(w[0] == "/api/run-phase2" for w in writes)
    data["/api/renewals/confirm-send"] = dict(confirmed=1, revision="second")
    send.click()
    expect(send).to_have_count(0)
    assert writes[-1][0] == "/api/run-phase2" and writes[-1][1]["revision"] == "second"
    p.get_by_label("Earlier months").click()
    expect(p.locator(".plot button")).to_have_count(1)
    p.get_by_label("Later months").click()
    p.locator(".plot button").last.click()
    expect(p.locator(".page-container select").first).to_have_value("2026-12")
    for metric in ["week", "month", "lapsed", "all"]:
        page("Dashboard")
        p.locator(".metric."+metric).click()
        expect(p.locator("h1")).to_have_text("Customers")
    data["/api/customers"]["customers"] = [dict(
        key="shared", names=["Asha", "Kiran"], policies=2, mobile="test", flags=[],
        next_due="2026-12-01", next_status=dict(key="expired", days=-18, label="Past"),
        terms=[dict(date="2026-12-01", status=dict(key="expired", days=-18, label="Past")),
               dict(date="2026-12-21", status=dict(key="due", days=2, label="Due in 2 days"))])]
    page("Dashboard")
    p.locator(".metric.week").click()
    expect(p.get_by_text("Due in 2 days", exact=False)).to_be_visible()
    page("Calls")
    expect(p.get_by_text("Urgent advisor follow-ups (1)", exact=False)).to_be_visible()
    expect(p.get_by_text("Due today · Urgent")).to_be_visible()
    expect(p.get_by_text("Call performance (2026-12)", exact=False)).to_be_visible()
    p.get_by_role("tab", name="Plan calls").click()
    toolbar = p.locator(".plan-sticky-toolbar")
    expect(toolbar).to_be_visible()
    expect(toolbar).to_contain_text("2 contacts")
    expect(toolbar).to_contain_text("₹7.80")
    expect(toolbar).to_contain_text("₹242.20")
    toolbar.get_by_role("button", name="Details").click()
    expect(toolbar).to_contain_text("Conservative reserve/call: ₹7.80")
    if os.getenv("SHOT_DIR"):
        p.set_viewport_size(dict(width=1440, height=900))
        p.locator(".calls-page").evaluate("el => el.style.opacity = '1'")
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_plan_sticky.png"), full_page=True, animations="disabled")
    boxes = p.locator("#plan tbody tr td:first-child input")
    expect(boxes).to_have_count(2)
    expect(p.get_by_text("Everyone listed was seen unpaid on the portal on or after 19 Dec", exact=False)).to_be_visible()
    p.get_by_text("Not calling now (2)", exact=False).click()
    expect(p.get_by_text("Last seen on the portal 3 Dec (16 days ago)")).to_be_visible()
    expect(p.get_by_text("Missing from the last check", exact=False)).to_be_visible()
    expect(p.locator("#plan").get_by_text("WhatsApp reminder range:", exact=False)).to_be_visible()
    expect(p.locator("#plan").get_by_text("Sent", exact=True)).to_be_visible()
    expect(p.locator("#plan").get_by_text("Unknown", exact=True)).to_be_visible()
    boxes.first.uncheck()
    data["/api/voice/candidates"]["candidates"].append(dict(rows[0], policy_no="3"))
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(boxes).to_have_count(2)
    expect(boxes.first).not_to_be_checked()
    expect(toolbar).to_contain_text("1 contact")
    expect(toolbar).to_contain_text("₹3.90")
    expect(boxes.last).to_be_checked()
    expect(p.locator("#plan").get_by_text("2 policies · one contact")).to_be_visible()
    data["/api/voice/candidates"]["candidates"].pop()
    p.clock.fast_forward(31000)
    expect(boxes).to_have_count(2)
    click("Refresh")
    expect(boxes.first).not_to_be_checked()
    batch_approved = dict(batch=dict(id="b", state="approved", created_at="2026-12-19T03:00:00Z"), policies=[
        dict(rows[0], cycle_attempts=0, dad_excluded=None, earliest_call_at="2026-12-20T07:10:00Z")])
    data["/api/voice/batch"] = batch_approved
    data["/api/voice/batches"] = dict(batches=[batch_approved])
    click("Refresh")
    # Non-blocking: an approved batch still allows creating another batch.
    expect(p.locator("#plan .premium-btn")).to_be_enabled()
    p.get_by_role("tab", name="Call queue").click()
    expect(p.get_by_text("Earliest call ·", exact=False)).to_be_visible()
    expect(p.get_by_text("Stop all calls in this batch")).to_be_visible()
    # An older Worker must not accept grouped actions, but emergency stop is still available.
    data["/api/voice/overview"].pop("contact_workflow_version")
    click("Refresh")
    expect(p.get_by_role("alert").filter(has_text="Voice Worker update required")).to_be_visible()
    expect(p.get_by_role("button", name="Remove contact")).to_be_disabled()
    expect(p.get_by_role("button", name="Stop all calls in this batch")).to_be_enabled()
    p.get_by_role("tab", name="Plan calls").click()
    expect(p.get_by_label("Language for Asha")).to_be_disabled()
    data["/api/voice/overview"]["contact_workflow_version"] = 1
    click("Refresh")
    expect(p.get_by_role("alert").filter(has_text="Voice Worker update required")).not_to_be_visible()
    # A Worker that runs but predates this app is named, and calling still works.
    old_worker = p.get_by_role("alert").filter(has_text="Voice Worker is older than this app")
    expect(old_worker).not_to_be_visible()
    data["/api/voice/overview"].pop("worker_version")
    click("Refresh")
    expect(old_worker).to_be_visible()
    data["/api/voice/overview"]["worker_version"] = 4
    click("Refresh")
    expect(old_worker).not_to_be_visible()
    p.get_by_role("tab", name="Call queue").click()
    expect(p.get_by_role("button", name="Remove contact")).to_be_enabled()
    status.update(running=True, phase="dadlink")
    emit()
    expect(p.locator("#current-batch")).to_contain_text("waiting for confirmation")
    status.update(running=False, phase=None, last_event=dict(id=12, phase="dadlink", batch_id="b",
        type="failed", message="WhatsApp send unconfirmed", at=FIXTURE_NOW.isoformat()))
    emit()
    expect(p.locator("#current-batch .banner-err")).to_contain_text("Check the chat")
    status["last_event"].update(id=13, type="dadlink_done", message="WhatsApp marked the message as sent.")
    emit()
    expect(p.locator("#current-batch .banner-ok")).to_contain_text("marked the message as sent")
    status.update(last_event=None)
    emit()
    # Multi-batch check: approved batch with retries/completed + awaiting_dad batch
    b_retry = dict(batch=dict(id="b-ret", state="calling", created_at="2026-12-19T02:00:00Z",
        progress=dict(total=3, policies_total=4, completed=1, calling=1, pending=1, queued=0, retries=1, skipped=0, failed=0)),
        policies=[dict(rows[0], cycle_attempts=1, batch_status="calling", dad_excluded=None, call_placed_at="2026-12-19T05:00:00Z", call_elapsed_sec=780, result_delayed=True, next_try_at="2026-12-20T11:00:00Z")])
    b_dad = dict(batch=dict(id="b-dad", state="awaiting_dad", created_at="2026-12-19T04:00:00Z",
        approval_url="https://example.test/a/tok",
        progress=dict(total=1, policies_total=1, completed=0, calling=0, pending=1, queued=1, retries=0, skipped=0, failed=0)),
        policies=[dict(rows[1], cycle_attempts=0, dad_excluded=None)])
    data["/api/voice/batches"] = dict(batches=[b_dad, b_retry])
    data["/api/voice/upcoming"] = dict(upcoming=[dict(policy_no="1", mobile="9000000001", name="Asha", try_no=2, next_try_at="2026-12-20T11:00:00Z", slot="evening")])
    click("Refresh")
    expect(p.get_by_text("Batch b-dad", exact=False)).to_be_visible()
    expect(p.get_by_text("Batch b-ret", exact=False)).to_be_visible()
    expect(p.get_by_text("1 retries", exact=False)).to_be_visible()
    expect(p.get_by_text("1 completed", exact=False)).to_be_visible()
    p.get_by_text("Show 1 contact", exact=False).last.click()
    expect(p.get_by_text("Result delayed")).to_be_visible()
    expect(p.get_by_text("13m elapsed")).to_be_visible()
    if os.getenv("SHOT_DIR"):
        p.set_viewport_size(dict(width=1440, height=900))
        p.locator(".calls-page").evaluate("el => el.style.opacity = '1'")
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_queue_multibatch.png"), full_page=True, animations="disabled")
    expect(p.locator("#retries")).to_contain_text("Asha")
    data["/api/voice/send-dad-link"] = dict(status="started")
    p.get_by_role("button", name="Send again on WhatsApp").click()
    assert writes[-1] == ("/api/voice/send-dad-link", dict(id="b-dad")), writes[-1]
    p.get_by_role("tab", name="Follow-ups").click()
    expect(p.get_by_text("Payment verification", exact=True)).to_be_visible()
    expect(p.get_by_text("Payment assistance", exact=True)).to_be_visible()
    expect(p.get_by_text("Transfer planned", exact=True)).to_be_visible()
    expect(p.get_by_text("Insurer claim (unverified)", exact=True)).to_be_visible()
    if os.getenv("SHOT_DIR"):
        p.set_viewport_size(dict(width=1440, height=900))
        p.locator(".calls-page").evaluate("el => el.style.opacity = '1'")
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_followups.png"), full_page=True, animations="disabled")
    # A lost result is settled from Follow-ups, whether or not the call happened.
    expect(p.locator("#verify-calls")).not_to_be_visible()
    data["/api/voice/overview"]["unverified_calls"] = [dict(id="lost/1", kind="customer", name="Asha", placed_at="2026-12-10T04:00:00Z",
        connected=None, duration_sec=None, disposition="result_unknown", summary="", language=None, needs_review=1, try_no=1,
        can_confirm_dialled=True, can_confirm_not_dialled=True)]
    click("Refresh")
    expect(p.locator("#verify-calls")).to_contain_text("Asha")
    expect(p.get_by_role("tab", name="Follow-ups")).to_contain_text("5")
    if os.getenv("SHOT_DIR"):
        p.locator(".calls-page").evaluate("el => el.style.opacity = '1'")
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_verify.png"), full_page=True, animations="disabled")
    before = len(writes)
    p.once("dialog", lambda d: d.dismiss())
    p.locator("#verify-calls").get_by_role("button", name="It was dialled").click()
    assert len(writes) == before, writes[before:]
    for label, action in [("It was dialled", "confirm-dialled"), ("Never dialled", "confirm-not-dialled")]:
        p.once("dialog", lambda d: d.accept())
        p.locator("#verify-calls").get_by_role("button", name=label).click()
        expect(p.locator(".banner-ok").first).to_be_visible()
        assert writes[-1] == (f"/api/voice/calls/lost%2F1/{action}", dict(confirmed=True)), writes[-1]
    data["/api/voice/overview"]["unverified_calls"] = []
    # Someone who spoke to the agent is not "not reached", and is not claimed as a confirmed delivery.
    data["/api/voice/candidates"].update(delivered=[], spoke=["1"])
    page("Dashboard")
    page("Calls")
    p.get_by_role("tab", name="Not reached").click()
    expect(p.locator("#unreached")).to_contain_text("Kiran")
    expect(p.locator("#unreached")).not_to_contain_text("Asha")
    expect(p.locator("#spoke")).to_contain_text("Asha")
    expect(p.locator("#spoke")).to_contain_text("delivery not confirmed")
    if os.getenv("SHOT_DIR"):
        p.locator(".calls-page").evaluate("el => el.style.opacity = '1'")
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_unreached.png"), full_page=True, animations="disabled")
    p.get_by_role("tab", name="Plan calls").click()
    expect(p.locator("#plan .premium-btn")).to_be_disabled()
    expect(p.get_by_role("button", name="Approve without Dad")).to_be_enabled()
    # Customers we could not reach stay in Plan calls: with the reason, unticked, and with the next step.
    normal = data["/api/voice/candidates"]
    miss = lambda day, remark: dict(at=f"2026-12-{day}T05:30:00Z", kind="busy", remark=remark, seconds=0, try_no=1)
    story = lambda remark, *attempts, last="busy": dict(attempts=list(attempts), dialled=len(attempts), missed=len(attempts), greeting_cuts=0, answer=None, last=last, remark=remark)
    person = lambda n, name, **k: dict(rows[0], policy_no=f"n{n}", name=name, mobile=f"900000010{n}", cycle_attempts=k.get("tries", 1), group="not_connected", max_tries=5, **k)
    three = story("Not picked up (3 times)", *[miss(d, "Not picked up") for d in (16, 17, 18)])
    chosen = person(1, "Extra Try", tries=3, history=three)
    data["/api/voice/candidates"] = dict(
        candidates=[dict(rows[0], group="to_call", tries=0, max_tries=5), person(2, "One Miss", tries=1, history=story("Line busy (on another call, or the call was cut)", miss(18, "Line busy")))],
        call_again=[chosen],
        excluded=[dict(chosen, reason="attempts"),
            person(3, "Evening Try", tries=1, reason="contact_today", ready_at="2026-12-19T12:00:00Z", history=story("Not picked up", miss(19, "Not picked up"))),
            person(4, "Old Check", tries=2, reason="portal_old", portal_seen_at="2026-12-03T05:00:00Z", portal_age_days=16, history=story("Could not connect: network gave no reason (may be switched off or out of coverage)", miss(17, "x"), miss(18, "x"))),
            person(5, "Greeting Cut", tries=2, reason="greeting_cuts", history=story("Call ended during the greeting, 2 times", miss(17, "x"), miss(18, "x"), last="greeting")),
            dict(policy_no="a1", name="Will Pay", mobile="9000000106", reason="answered", group="not_now", to_date="2026-12-24", premium="900",
                history=story("Said they will pay", miss(18, "Said they will pay"), last="answered"))])
    page("Dashboard")
    page("Calls")
    p.get_by_role("tab", name="Plan calls").click()
    missed = p.locator("#not-connected")
    expect(missed).to_contain_text("Not connected (5)")
    expect(missed.locator("tbody tr")).to_have_count(5)
    expect(missed.locator("tbody input")).to_have_count(2)
    for box in missed.locator("tbody input").all():
        expect(box).not_to_be_checked()
    expect(p.get_by_label("Call Asha", exact=True)).to_be_checked()
    expect(toolbar).to_contain_text("1 contact")
    row = lambda name: missed.locator("tbody tr").filter(has_text=name)
    expect(row("Extra Try")).to_contain_text("3 of 5")
    expect(row("Extra Try")).to_contain_text("Not picked up (3 times)")
    expect(row("Extra Try")).to_contain_text("Ready · extra try")
    row("Extra Try").get_by_text("All tries").click()
    expect(row("Extra Try")).to_contain_text("16 Dec")
    expect(row("Evening Try")).to_contain_text("Ready after 19 Dec, 5:30")
    expect(row("Old Check").get_by_role("button", name="Scrape first")).to_be_visible()
    expect(row("Greeting Cut")).to_contain_text("Dad should call")
    p.get_by_text("Not calling now (1)", exact=False).click()
    expect(p.locator("#plan .excluded")).to_contain_text("Said they will pay")
    if os.getenv("SHOT_DIR"):
        p.locator(".calls-page").evaluate("el => el.style.opacity = '1'")
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_not_connected.png"), full_page=True, animations="disabled")
        p.set_viewport_size(dict(width=390, height=820))
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_not_connected_phone.png"), full_page=True, animations="disabled")
        p.set_viewport_size(dict(width=1440, height=900))
    # A plan without an extra try never claims one; choosing one says so and tells the Worker.
    asked = []
    data["/api/voice/batches"] = dict(batches=[], id="new", rejected=[])
    def approve():
        p.once("dialog", lambda d: (asked.append(d.message), d.accept()))
        p.get_by_role("button", name="Approve without Dad").click()
        expect(p.locator(".banner-ok").first).to_contain_text("Approved")
        return [w for w in writes if w[0] == "/api/voice/batches"][-1][1]
    assert approve() == dict(policy_nos=["1"], skip_dad=True)
    assert "extra try" not in asked[-1]
    click("Select all ready (2)")
    expect(toolbar).to_contain_text("3 contacts")
    assert approve() == dict(policy_nos=["1", "n2", "n1"], skip_dad=True, extra=True)
    assert "extra try you chose" in asked[-1], asked[-1]
    # Another missed call since the tick needs a new decision.
    data["/api/voice/candidates"]["candidates"][1]["tries"] = 2
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    click("Refresh")
    expect(p.get_by_label("Call One Miss again")).not_to_be_checked()
    expect(p.get_by_label("Call Extra Try again")).to_be_checked()
    # One call to one of them, with the same explicit choice.
    data["/api/voice/call-now"] = dict(submitted=True)
    p.once("dialog", lambda d: (asked.append(d.message), d.accept()))
    row("Extra Try").get_by_role("button", name="Test now").click()
    expect(p.locator("#history")).to_be_visible()
    assert writes[-1] == ("/api/voice/call-now", dict(confirmed=True, test=True, batch="", mobile="9000000101", policy_nos=["n1"], extra=True)), writes[-1]
    assert "3 of 5 tries used. This is an extra try" in asked[-1], asked[-1]
    # How often calls connect: a share only when there are enough calls to mean something.
    data["/api/voice/overview"]["reach"] = dict(days=30, enough_calls=20, total=dict(key="all", dialled=40, picked_up=18, talked=9, enough=True),
        by_time=[dict(key="10–12", dialled=30, picked_up=15, talked=6, enough=True), dict(key="4–7", dialled=10, picked_up=3, talked=3, enough=False)],
        by_try=[dict(key="1", dialled=25, picked_up=10, talked=5, enough=True)])
    p.get_by_role("tab", name="Overview").click()
    click("Refresh")
    expect(p.locator("#reach tr").filter(has_text="10–12")).to_contain_text("15 (50%)")
    expect(p.locator("#reach tr").filter(has_text="4–7")).to_contain_text("too few calls to judge")
    expect(p.locator("#reach tr").filter(has_text="4–7")).not_to_contain_text("%")
    # Today's check: nothing when the Worker could not check, all good when empty, otherwise what to do and where.
    expect(p.locator("#todays-check")).to_have_count(0)
    data["/api/voice/overview"]["check"] = []
    click("Refresh")
    expect(p.locator("#todays-check")).to_contain_text("all good")
    data["/api/voice/overview"]["check"] = [
        dict(id="stopped", level="stop", text="The calling service has stopped checking the queue. No calls are going out.", action="Ask the person who maintains the app to look at the Voice Worker.", tab=None),
        dict(id="due_soon", level="act", text="7 customers due today or tomorrow: 3 not called yet, 4 not connected. No call is booked for them.", action="Plan their calls now, or ring them yourself.", tab="plan")]
    click("Refresh")
    expect(p.locator("#todays-check li")).to_have_count(2)
    expect(p.locator("#todays-check")).to_contain_text("Calling problem: The calling service has stopped")
    if os.getenv("SHOT_DIR"):
        p.locator(".calls-page").evaluate("el => el.style.opacity = '1'")
        p.screenshot(path=os.path.join(os.getenv("SHOT_DIR"), "calls_reach.png"), full_page=True, animations="disabled")
    p.locator("#todays-check").get_by_role("button", name="Open Plan calls").click()
    expect(p.get_by_role("tab", name="Plan calls")).to_have_attribute("aria-selected", "true")
    data["/api/voice/overview"].pop("check")
    planned = [w for w in writes if w[0] in ("/api/voice/batches", "/api/voice/call-now")]
    assert len(planned) == 3, planned
    data["/api/voice/candidates"] = normal
    data["/api/voice/batches"] = dict(batches=[b_dad, b_retry])
    page("Dashboard")
    page("Calls")
    p.get_by_role("tab", name="Call history").click()
    expect(p.locator("#history")).to_contain_text("₹3.90")
    expect(p.locator("#history")).to_contain_text("45s")
    click("Voice settings")
    expect(p.locator("#voice-settings")).to_be_in_viewport()
    click("Templates")
    expect(p.locator("#messages")).to_be_in_viewport()
    page("Calls")
    p.get_by_role("tab", name="Plan calls").click()
    p.get_by_text("Not calling now (2)", exact=False).click()
    click("Scrape first")
    expect(p.locator("h1")).to_have_text("Dashboard")
    for title in ["Calls", "Customers", "Monthly Register", "Renewed Schedules", "Renewals CSV", "Settings", "Guide", "Dashboard"]:
        p.set_viewport_size(dict(width=1440, height=900))
        page(title)
        p.wait_for_timeout(320)
        for width in [390, 320]:
            p.set_viewport_size(dict(width=width, height=820))
            assert p.locator(".main-content").evaluate("e => e.scrollWidth <= e.clientWidth"), (title, width)
    p.set_viewport_size(dict(width=1440, height=900))
    data["/api/run"] = dict(status="started")
    p.locator(".prepare-action").click()
    click("Continue without downloading")
    expect(p.locator(".prepare-action")).to_be_disabled()
    status.update(running=True, phase="scrape", mode="notice", started_at=FIXTURE_NOW.isoformat())
    emit()
    click("Stop")
    assert writes[-1][0] == "/api/stop"
    status.update(running=False, last_event=dict(id=1, type="stopped", message="Stopped", at=FIXTURE_NOW.isoformat()))
    status["csv"]["pending"] = 0
    emit()
    expect(p.locator(".prepare-action")).to_be_enabled()
    click("See log")
    click("Clear")
    data["/api/renewals/months"]["months"] = []
    status["last_event"].update(id=2, type="scrape_done", count=2)
    emit()
    expect(p.get_by_label("Close review")).to_be_visible()
    p.get_by_label("Close review").click()
    expect(p.locator(".empty-chart")).to_be_visible()
    # The Settings check advertises a verified release and the Dashboard
    # starts exactly one installation. Never invoke the real installer.
    status["update"] = dict(current="v124-abc1234", latest="", configured=True, available=False, source_copy=False, installing=False)
    emit()
    page("Settings")
    checked = dict(status["update"], latest="v125-abc1234", available=True)
    data["/api/update/check"] = checked
    click("Check now")
    expect(p.get_by_text("Version v125-abc1234 is available", exact=False)).to_be_visible()
    status["update"] = checked.copy()
    emit()
    page("Dashboard")
    expect(p.get_by_role("button", name="Update now")).to_be_enabled()
    status["running"] = True
    emit()
    expect(p.get_by_role("button", name="Update now")).to_be_disabled()
    status["running"] = False
    emit()
    failures.add("/api/update/install")
    p.once("dialog", lambda d: d.accept())
    click("Update now")
    expect(p.get_by_text("Test failure", exact=True)).to_be_visible()
    expect(p.get_by_role("button", name="Update now")).to_be_enabled()
    failures.remove("/api/update/install")
    p.once("dialog", lambda d: d.accept())
    data["/api/update/install"] = dict(status="installing", version="v125-abc1234")
    click("Update now")
    expect(p.get_by_text("Installing the new version", exact=False)).to_be_visible()
    assert len([w for w in writes if w[0] == "/api/update/install"]) == 2
    assert not errors, errors
    assert not [w for w in writes if w[0].startswith("/api/voice/") and w[0] not in ("/api/voice/sync", "/api/voice/send-dad-link")
                and w not in planned
                and not w[0].startswith("/api/voice/calls/lost%2F1/")]
    print("Dashboard smoke checks passed. All network traffic mocked.")
    browser.close()
