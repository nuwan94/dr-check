"""Email an alert when a doc.lk doctor session is open for booking.

Exit codes: 0 = checked, 3 = API unreachable (retry with --browser), 1 = other error.
"""

import json
import os
import smtplib
import sys
import urllib.request
from email.message import EmailMessage

API_URL = "https://www.doc.lk/api/doctor-sessions"
PAGE_URL = (
    "https://www.doc.lk/channel/5555?doctor=A.M.+DEEPAL+K.+ATTANAYAKE"
    "&hospital=74&specialization=0&date="
)
PAYLOAD = {"hospital_doctor_id": 5555}
SMTP_VARS = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "ALERT_EMAIL")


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


def build_email(doctor, hospital, open_sessions):
    lines = [f"{doctor} has sessions open for booking at {hospital}:", ""]
    lines += [
        f"- {session['sessionAt']} (Sri Lanka time), {specialization}, "
        f"{session.get('activePatients', '?')} patients booked"
        for specialization, session in open_sessions
    ]
    lines += ["", f"Book here: {PAGE_URL}"]

    message = EmailMessage()
    message["Subject"] = f"Booking open: {doctor} ({len(open_sessions)} session(s))"
    message["From"] = os.environ["SMTP_USER"]
    message["To"] = os.environ["ALERT_EMAIL"]
    message.set_content("\n".join(lines))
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
