"""Email an alert when Dr. Attanayake has a session open for booking near Gampaha.

Exit codes: 0 = checked, 3 = API unreachable (retry with --browser), 1 = other error.
"""

import json
import os
import smtplib
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from html import escape

API_URL = "https://www.doc.lk/api/doctor-sessions"
DOCTOR = "A.M. DEEPAL K. ATTANAYAKE"
# (hospital id, hospital_doctor_id) for each hospital to check.
HOSPITALS = [(74, 5555), (322, 30382), (169, 15289), (337, 30415)]
WINDOW_DAYS = 30  # only sessions this many days ahead count
SLOTS_PER_HOSPITAL = 3  # slots shown per hospital in the email
SMTP_VARS = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "ALERT_EMAIL")

FONT = "font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
INK, MUTED, LINE, BLUE, TINT = "#17212b", "#5f6b76", "#dfe4ea", "#1d4ed8", "#eaf0fd"


def page_url(hospital_id, hospital_doctor_id):
    return (
        f"https://www.doc.lk/channel/{hospital_doctor_id}?doctor={DOCTOR.replace(' ', '+')}"
        f"&hospital={hospital_id}&specialization=0&date="
    )


def payload(hospital_id, hospital_doctor_id):
    return {
        "hospital_doctor_id": str(hospital_doctor_id),
        "hospital": str(hospital_id),
        "consultation_mode": "physical",
    }


def fetch_api(hospital_id, hospital_doctor_id):
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(payload(hospital_id, hospital_doctor_id)).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; availability-check)",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def browser_fetcher():
    """Return (fetch, close): fetch calls the API from inside a doc.lk page in headless Chromium."""
    from playwright.sync_api import sync_playwright

    playwright = sync_playwright().start()
    browser = playwright.chromium.launch()
    page = browser.new_page()
    page.goto(page_url(*HOSPITALS[0]), wait_until="domcontentloaded", timeout=60_000)

    def fetch(hospital_id, hospital_doctor_id):
        return page.evaluate(
            """async ([url, payload]) => {
                const response = await fetch(url, {
                    method: "POST",
                    headers: {"Content-Type": "application/json", "Accept": "application/json"},
                    body: JSON.stringify(payload),
                });
                if (!response.ok) throw new Error("HTTP " + response.status);
                return response.json();
            }""",
            [API_URL, payload(hospital_id, hospital_doctor_id)],
        )

    def close():
        browser.close()
        playwright.stop()

    return fetch, close


def parse(data, hospital_id, hospital_doctor_id):
    """Return one hospital's sessions, sorted by time."""
    body = data["response"]
    # An empty schedule may come back as [] rather than {}.
    sessions = [
        {
            "when": datetime.fromisoformat(session["sessionAt"]),
            "specialization": specialization,
            "booked": session.get("activePatients", "?"),
            "can_book": session.get("canBook") is True,
        }
        for specialization, items in (body["sessions"] or {}).items()
        for session in items
    ]
    sessions.sort(key=lambda s: s["when"])
    return {
        "name": body["hospital"]["name"],
        "url": page_url(hospital_id, hospital_doctor_id),
        "sessions": sessions,
    }


def open_hospitals(hospitals, now):
    """Keep bookable sessions inside the window; sort hospitals by their earliest one."""
    end = now + timedelta(days=WINDOW_DAYS)
    result = []
    for hospital in hospitals:
        slots = [s for s in hospital["sessions"] if s["can_book"] and s["when"] <= end]
        if slots:
            result.append({**hospital, "slots": slots})
    result.sort(key=lambda h: h["slots"][0]["when"])
    return result


def clock(when):
    return when.strftime("%I:%M %p").lstrip("0")


def html_card(slot):
    when = slot["when"]
    return (
        '<td width="50%" valign="top" style="padding:4px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="border:1px solid {LINE};border-radius:10px;border-collapse:separate;">'
        f'<tr><td style="{FONT}padding:10px 12px;color:{INK};">'
        f'<div style="font-size:16px;font-weight:700;line-height:22px;">{when:%a} {when.day} {when:%b}</div>'
        f'<div style="font-size:13px;line-height:18px;color:{MUTED};">{clock(when)}</div></td></tr>'
        f'<tr><td style="{FONT}padding:7px 12px;background:{TINT};border-radius:0 0 9px 9px;'
        f'font-size:13px;line-height:18px;color:{BLUE};">'
        f'<span style="font-size:18px;font-weight:700;">{slot["booked"]}</span> booked</td></tr></table></td>'
    )


def html_section(hospital):
    shown = hospital["slots"][:SLOTS_PER_HOSPITAL]
    more = len(hospital["slots"]) - len(shown)
    specializations = ", ".join(dict.fromkeys(s["specialization"] for s in shown))
    cards = [html_card(s) for s in shown]
    if len(cards) % 2:
        cards.append('<td width="50%"></td>')
    rows = "".join(f"<tr>{cards[i]}{cards[i + 1]}</tr>" for i in range(0, len(cards), 2))
    more_line = (
        f'<div style="{FONT}font-size:13px;color:{MUTED};padding:2px 4px 0;">+{more} more on doc.lk</div>'
        if more
        else ""
    )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:20px;">'
        f'<tr><td style="{FONT}padding:0 4px 6px;color:{INK};">'
        f'<div style="font-size:15px;font-weight:700;line-height:21px;">{escape(hospital["name"])}</div>'
        f'<div style="font-size:13px;line-height:18px;color:{MUTED};">{escape(specializations)}</div></td>'
        '<td align="right" valign="top" style="padding:0 4px 6px;white-space:nowrap;">'
        f'<a href="{escape(hospital["url"])}" style="{FONT}display:inline-block;background:{BLUE};color:#ffffff;'
        'text-decoration:none;font-size:14px;font-weight:700;padding:7px 14px;border-radius:8px;">Book</a></td></tr></table>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="table-layout:fixed;">{rows}</table>'
        f"{more_line}"
    )


def html_body(hospitals, failed):
    count = len(hospitals)
    note = (
        f'<div style="{FONT}font-size:12px;line-height:18px;color:{MUTED};padding:20px 4px 0;">'
        f'Could not check: {escape(", ".join(failed))}.</div>'
        if failed
        else ""
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light"></head>'
        '<body style="margin:0;padding:0;background:#eef1f4;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef1f4;">'
        '<tr><td align="center" style="padding:20px 10px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:460px;background:#ffffff;border-radius:12px;">'
        f'<tr><td style="{FONT}padding:22px 16px;color:{INK};"><div style="padding:0 4px;">'
        '<div style="font-size:22px;font-weight:700;line-height:28px;">'
        f'Booking open at {count} hospital{"" if count == 1 else "s"}</div>'
        f'<div style="font-size:14px;line-height:21px;color:{MUTED};padding-top:4px;">'
        f"Dr. {escape(DOCTOR.title())}<br>Next {WINDOW_DAYS} days, earliest visit first</div></div>"
        f'{"".join(html_section(h) for h in hospitals)}{note}</td></tr></table></td></tr></table></body></html>'
    )


def text_body(hospitals, failed):
    lines = [f"Dr. {DOCTOR.title()}: sessions open in the next {WINDOW_DAYS} days", ""]
    for hospital in hospitals:
        lines.append(hospital["name"])
        for slot in hospital["slots"][:SLOTS_PER_HOSPITAL]:
            when = slot["when"]
            lines.append(
                f"- {when:%a} {when.day} {when:%b %Y}, {when:%H:%M} (Sri Lanka time), {slot['booked']} booked"
            )
        more = len(hospital["slots"]) - SLOTS_PER_HOSPITAL
        if more > 0:
            lines.append(f"- +{more} more on doc.lk")
        lines += [f"Book: {hospital['url']}", ""]
    if failed:
        lines.append(f"Could not check: {', '.join(failed)}.")
    return "\n".join(lines).strip()


def build_email(hospitals, failed=()):
    first = hospitals[0]["slots"][0]["when"]
    message = EmailMessage()
    message["Subject"] = f"Booking open: Dr. {DOCTOR.title()}, from {first.day} {first:%b}"
    message["From"] = os.environ["SMTP_USER"]
    message["To"] = os.environ["ALERT_EMAIL"]
    if os.environ.get("CC_EMAIL"):  # optional; comma-separate several addresses
        message["Cc"] = os.environ["CC_EMAIL"]
    message.set_content(text_body(hospitals, failed))
    message.add_alternative(html_body(hospitals, failed), subtype="html")
    return message


def smtp_login():
    missing = [name for name in SMTP_VARS if not os.environ.get(name)]
    if missing:
        sys.exit(f"Missing secrets: {', '.join(missing)}")
    host, port = os.environ["SMTP_HOST"], int(os.environ["SMTP_PORT"])
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=30)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
        server.starttls()
    server.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
    return server


def collect(fetch):
    """Fetch every hospital; a failing one is skipped and reported."""
    hospitals, failed = [], []
    for hospital_id, hospital_doctor_id in HOSPITALS:
        try:
            hospitals.append(parse(fetch(hospital_id, hospital_doctor_id), hospital_id, hospital_doctor_id))
        except Exception as error:
            print(f"Could not read hospital {hospital_id}: {error!r}", file=sys.stderr)
            failed.append(f"hospital {hospital_id}")
    return hospitals, failed


def main():
    use_browser = "--browser" in sys.argv
    close = None
    try:
        if use_browser:
            fetch, close = browser_fetcher()
        else:
            fetch = fetch_api
        hospitals, failed = collect(fetch)
    except Exception as error:
        print(f"Could not start the browser: {error!r}", file=sys.stderr)
        return 1
    finally:
        if close:
            close()

    if not hospitals:
        return 1 if use_browser else 3

    now = datetime.now(timezone(timedelta(hours=5, minutes=30))).replace(tzinfo=None)
    for hospital in hospitals:
        print(f"{hospital['name']}: {len(hospital['sessions'])} session(s)")
        for s in hospital["sessions"]:
            print(f"  {s['when']} canBook={s['can_book']} booked={s['booked']} ({s['specialization']})")

    to_send = open_hospitals(hospitals, now)
    print(f"{len(to_send)} hospital(s) with sessions open in the next {WINDOW_DAYS} days")
    if to_send:
        with smtp_login() as server:
            server.send_message(build_email(to_send, failed))
        print("Alert email sent.")
    elif os.environ.get("VERIFY_SMTP") == "true":
        # Manual runs prove the secrets work without sending anything.
        with smtp_login():
            print("SMTP login OK. No email sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
