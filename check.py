"""Email an alert when a doc.lk doctor session is open for booking.

Exit codes: 0 = checked, 3 = API unreachable (retry with --browser), 1 = other error.
"""

import json
import os
import smtplib
import sys
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from html import escape

API_URL = "https://www.doc.lk/api/doctor-sessions"
PAGE_URL = (
    "https://www.doc.lk/channel/5555?doctor=A.M.+DEEPAL+K.+ATTANAYAKE"
    "&hospital=74&specialization=0&date="
)
PAYLOAD = {"hospital_doctor_id": 5555}
SMTP_VARS = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "ALERT_EMAIL")

FONT = "font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
INK, MUTED, LINE, BLUE, TINT = "#17212b", "#5f6b76", "#dfe4ea", "#1d4ed8", "#eaf0fd"


def fetch_api():
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(PAYLOAD).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; availability-check)",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch_browser():
    """Call the API from inside the doctor's page in headless Chromium."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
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
                [API_URL, PAYLOAD],
            )
        finally:
            browser.close()


def parse(data):
    """Return (doctor, hospital, all sessions as (specialization, session))."""
    body = data["response"]
    # An empty schedule may come back as [] rather than {}.
    sessions = [
        (specialization, session)
        for specialization, items in (body["sessions"] or {}).items()
        for session in items
    ]
    return body["doctor"]["displayname"], body["hospital"]["name"], sessions


def html_card(when, count):
    time = when.strftime("%I:%M %p").lstrip("0")
    return (
        '<td width="50%" valign="top" style="padding:4px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="border:1px solid {LINE};border-radius:10px;border-collapse:separate;">'
        f'<tr><td style="{FONT}padding:10px 12px;color:{INK};">'
        f'<div style="font-size:16px;font-weight:700;line-height:22px;">{when:%a} {when.day} {when:%b}</div>'
        f'<div style="font-size:13px;line-height:18px;color:{MUTED};">{time}</div></td></tr>'
        f'<tr><td style="{FONT}padding:7px 12px;background:{TINT};border-radius:0 0 9px 9px;'
        f'font-size:13px;line-height:18px;color:{BLUE};">'
        f'<span style="font-size:18px;font-weight:700;">{count}</span> booked</td></tr></table></td>'
    )


def html_body(doctor, hospital, specializations, rows):
    """Two session cards per row, grouped by month. Inline styles for mail apps."""
    months = {}
    for when, count in rows:
        months.setdefault(f"{when:%B %Y}", []).append(html_card(when, count))

    blocks = ""
    for month, cards in months.items():
        if len(cards) % 2:
            cards.append('<td width="50%"></td>')
        table = "".join(f"<tr>{cards[i]}{cards[i + 1]}</tr>" for i in range(0, len(cards), 2))
        blocks += (
            f'<div style="font-size:14px;font-weight:700;padding:18px 4px 4px;">{month}</div>'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="table-layout:fixed;">{table}</table>'
        )

    title = f"{len(rows)} session{'' if len(rows) == 1 else 's'} open"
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
        f'<div style="font-size:22px;font-weight:700;line-height:28px;">{title}</div>'
        f'<div style="font-size:14px;line-height:21px;color:{MUTED};padding:4px 0 16px;">'
        f'Dr. {escape(doctor.title())}<br>{escape(specializations)}, {escape(hospital)}</div>'
        f'<a href="{escape(PAGE_URL)}" style="display:block;background:{BLUE};color:#ffffff;'
        'text-decoration:none;text-align:center;font-size:16px;font-weight:700;padding:14px;'
        'border-radius:8px;">Book on doc.lk</a></div>'
        f"{blocks}</td></tr></table></td></tr></table></body></html>"
    )


def build_email(doctor, hospital, open_sessions):
    rows = sorted(
        (datetime.fromisoformat(session["sessionAt"]), session.get("activePatients", "?"))
        for _, session in open_sessions
    )
    specializations = ", ".join(dict.fromkeys(name for name, _ in open_sessions))
    first = rows[0][0]

    lines = [f"Dr. {doctor.title()} has sessions open for booking at {hospital}:", ""]
    lines += [
        f"- {when:%a} {when.day} {when:%b %Y}, {when:%H:%M} (Sri Lanka time), {count} booked"
        for when, count in rows
    ]
    lines += ["", f"Book here: {PAGE_URL}"]

    message = EmailMessage()
    message["Subject"] = f"Booking open: Dr. {doctor.title()}, from {first.day} {first:%b}"
    message["From"] = os.environ["SMTP_USER"]
    message["To"] = os.environ["ALERT_EMAIL"]
    if os.environ.get("CC_EMAIL"):  # optional; comma-separate several addresses
        message["Cc"] = os.environ["CC_EMAIL"]
    message.set_content("\n".join(lines))
    message.add_alternative(html_body(doctor, hospital, specializations, rows), subtype="html")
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


def main():
    fetch = fetch_browser if "--browser" in sys.argv else fetch_api
    try:
        doctor, hospital, sessions = parse(fetch())
    except Exception as error:
        print(f"Could not read the schedule: {error!r}", file=sys.stderr)
        return 1 if "--browser" in sys.argv else 3

    open_sessions = [item for item in sessions if item[1].get("canBook") is True]
    print(f"{doctor} at {hospital}: {len(sessions)} session(s), {len(open_sessions)} open")
    for specialization, session in sessions:
        print(
            f"  {session.get('sessionAt')} status={session.get('status')} "
            f"canBook={session.get('canBook')} ({specialization})"
        )

    if open_sessions:
        with smtp_login() as server:
            server.send_message(build_email(doctor, hospital, open_sessions))
        print("Alert email sent.")
    elif os.environ.get("VERIFY_SMTP") == "true":
        # Manual runs prove the secrets work without sending anything.
        with smtp_login():
            print("SMTP login OK. No email sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
