"""Generate and deliver validated V3 reports; test sends use an isolated ledger."""
import argparse
import base64
import hashlib
import os
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
import smtplib
import requests

import main
import verified_report as report
import vacancy_history
import preliminary_leads
from openpyxl import load_workbook


def message_for(path, sender, recipient, test_delivery=False, leads_path=None, verified_count=None, lead_count=0, leads_workbook=None):
    msg = EmailMessage()
    msg["Subject"] = ("[TEST] " if test_delivery else "") + f"JobRadar daily verified report {path.stem}"
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(("One-time delivery validation; no action required. " if test_delivery else "") +
                    "Attached is the single-sheet V3 report. Listings were checked "
                    "against official employer ATS sources. Confirm eligibility with the employer. " +
                    (f"Verified vacancies: {verified_count}. Daily verified target: 60; shortfall: {max(0,60-verified_count)}. " if verified_count is not None else "") +
                    (f"A separate preliminary {'Excel workbook' if leads_workbook else 'CSV'} contains {lead_count} unverified platform leads. "
                     "These are not confirmed fresh or open vacancies; check each source before applying." if leads_path else ""))
    msg.add_attachment(path.read_bytes(), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=path.name)
    if leads_workbook:
        msg.add_attachment(leads_workbook.read_bytes(), maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",filename=leads_workbook.name)
    elif leads_path:
        msg.add_attachment(leads_path.read_bytes(), maintype="text", subtype="csv", filename=leads_path.name)
    return msg


def deliver(path, *, test_delivery=False):
    if test_delivery and os.environ.get("JOBRADAR_DELIVERY_TEST") != "1":
        raise RuntimeError("Explicit one-time delivery test authorization required")
    if not test_delivery and os.getenv('JOBRADAR_ENFORCE_CUTOFF') == '1':
        report.assert_reporting_cutoff()
    ledger = "v3_delivery_test" if test_delivery else "v3_delivery"
    day = datetime.strptime(path.stem, "%d-%m-%Y").date()
    if day != datetime.now(main.IST).date():
        raise RuntimeError("Refusing to send a stale report")
    verified_count = report.validate_workbook(path, day)
    leads_path = preliminary_leads.path_for(path.parent,day)
    leads = []
    leads_workbook = None
    if os.getenv('JOBRADAR_PRELIMINARY_ENABLED') == '1' and leads_path.exists():
        leads = preliminary_leads.read(leads_path)
        if not all(report.published_in_window(row['reported_at'],day) for row in leads):
            raise ValueError('Preliminary lead outside source-reported date window')
        candidate = preliminary_leads.workbook_path(path.parent,day)
        if candidate.is_file():
            preliminary_leads.validate_workbook(candidate,leads,day)
            leads_workbook = candidate
    else:
        leads_path = None
    use_resend = bool(os.getenv("RESEND_API_KEY"))
    required = ("DATABASE_URL", "REPORT_TO") if use_resend else ("DATABASE_URL", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "REPORT_TO")
    for key in required:
        if not os.environ.get(key):
            raise RuntimeError(f"Missing delivery configuration: {key}")
    digest = hashlib.sha256(path.read_bytes() + (leads_path.read_bytes() if leads_path else b'') + (leads_workbook.read_bytes() if leads_workbook else b'')).hexdigest()
    sender = (os.getenv("REPORT_FROM") or "JobRadar AI <onboarding@resend.dev>") if use_resend else os.environ["SMTP_USER"]
    msg = message_for(path, sender, os.environ["REPORT_TO"], test_delivery, leads_path, verified_count, len(leads), leads_workbook)
    provider = "Resend" if use_resend else "SMTP"
    use_history = vacancy_history.enabled() and not test_delivery
    rows = []
    if use_history:
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = [dict(zip(report.HEADERS, values)) for values in
                    workbook.active.iter_rows(min_row=2, values_only=True)]
        finally:
            workbook.close()
    # Claim a date durably before delivery. An ambiguous provider outcome must never be
    # auto-retried; an operator must reconcile it to avoid duplicate emails.
    with main.db() as conn:
        conn.execute(f"""CREATE TABLE IF NOT EXISTS {ledger} (
            day DATE PRIMARY KEY, digest TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'sent')))""")
        claimed = conn.execute(f"""INSERT INTO {ledger}(day, digest, status)
            VALUES (%s, %s, 'pending') ON CONFLICT(day) DO NOTHING RETURNING day""",
            (day, digest)).fetchone()
        if not claimed:
            previous = conn.execute(f"SELECT status FROM {ledger} WHERE day = %s",
                                    (day,)).fetchone()
            if previous and previous["status"] == "sent":
                print("Test email already accepted by provider; skipping duplicate." if test_delivery else
                      "Daily V3 report already delivered; skipping duplicate email.")
                return
            raise RuntimeError("Previous delivery outcome uncertain; manual reconciliation required")
        if use_history:
            vacancy_history.claim(conn, day, rows, report.vacancy_key)
            vacancy_history.claim(conn, day, leads, preliminary_leads.key)
    # Failures before sending are safe to release; once send_message starts,
    # preserve the pending marker if anything is uncertain.
    started = False
    try:
        if use_resend:
            payload = {
                "from": sender,
                "to": [os.environ["REPORT_TO"]],
                "subject": str(msg["Subject"]),
                "text": msg.get_body(preferencelist=("plain",)).get_content(),
                "attachments": [{"filename": attachment.get_filename(),
                                 "content": base64.b64encode(attachment.get_payload(decode=True)).decode("ascii")}
                                for attachment in msg.iter_attachments()],
            }
            started = True
            response = requests.post(
                "https://api.resend.com/emails",
                headers={"Authorization": "Bearer " + os.environ["RESEND_API_KEY"],
                         "Content-Type": "application/json",
                         "Idempotency-Key": f"jobradar-v3-{'test' if test_delivery else 'daily'}-{day.isoformat()}"},
                json=payload, timeout=(5, 60), allow_redirects=False)
            # Never log provider response bodies, credentials or recipient data.
            if not 200 <= response.status_code < 300:
                raise RuntimeError(f"Resend did not accept the email (HTTP {response.status_code})")
            result = response.json()
            if not isinstance(result, dict) or not result.get("id"):
                raise RuntimeError("Resend acceptance could not be confirmed")
        else:
            with smtplib.SMTP_SSL(os.environ["SMTP_HOST"],
                                 int(os.getenv("SMTP_PORT") or "465"), timeout=30) as smtp:
                smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                started = True
                refused = smtp.send_message(msg)
                if refused:
                    raise RuntimeError("SMTP refused one or more recipients")
        with main.db() as conn:
            conn.execute(f"UPDATE {ledger} SET status = 'sent' WHERE day = %s AND digest = %s",
                         (day, digest))
        print(f"Test email accepted by {provider}; test ledger marked sent." if test_delivery else
              f"Daily V3 email accepted by {provider}; delivery ledger marked sent.")
    except Exception:
        if not started:
            with main.db() as conn:
                conn.execute(f"DELETE FROM {ledger} WHERE day = %s AND digest = %s AND status = 'pending'",
                             (day, digest))
                if use_history:
                    vacancy_history.release(conn, day)
        raise


def run():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--deliver", type=Path)
    group.add_argument("--test-delivery", type=Path)
    args = parser.parse_args()
    if args.test_delivery:
        deliver(args.test_delivery, test_delivery=True)
    elif args.deliver:
        deliver(args.deliver)
    else:
        path = report.generate()
        print(f"Validated report: {path}")


if __name__ == "__main__":
    run()
