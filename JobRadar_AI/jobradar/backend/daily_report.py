"""Generate and deliver validated V3 reports; test sends use an isolated ledger."""
import argparse
import hashlib
import os
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
import smtplib

import main
import verified_report as report


def message_for(path, sender, recipient, test_delivery=False):
    msg = EmailMessage()
    msg["Subject"] = ("[TEST] " if test_delivery else "") + f"JobRadar daily verified report {path.stem}"
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(("One-time delivery validation; no action required. " if test_delivery else "") +
                    "Attached is the single-sheet V3 report. Listings were checked "
                    "against official employer ATS sources. Confirm eligibility with the employer.")
    msg.add_attachment(path.read_bytes(), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=path.name)
    return msg


def deliver(path, *, test_delivery=False):
    if test_delivery and os.environ.get("JOBRADAR_DELIVERY_TEST") != "1":
        raise RuntimeError("Explicit one-time delivery test authorization required")
    ledger = "v3_delivery_test" if test_delivery else "v3_delivery"
    day = datetime.strptime(path.stem, "%d-%m-%Y").date()
    if day != datetime.now(main.IST).date():
        raise RuntimeError("Refusing to send a stale report")
    report.validate_workbook(path, day)
    for key in ("DATABASE_URL", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "REPORT_TO"):
        if not os.environ.get(key):
            raise RuntimeError(f"Missing delivery configuration: {key}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    msg = message_for(path, os.environ["SMTP_USER"], os.environ["REPORT_TO"], test_delivery)
    # Claim a date durably before SMTP. An ambiguous SMTP outcome must never be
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
                print("Test email already accepted by SMTP; skipping duplicate." if test_delivery else
                      "Daily V3 report already delivered; skipping duplicate email.")
                return
            raise RuntimeError("Previous delivery outcome uncertain; manual reconciliation required")
    # Failures before sending are safe to release; once send_message starts,
    # preserve the pending marker if anything is uncertain.
    started = False
    try:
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
        print("Test email accepted by SMTP; test ledger marked sent." if test_delivery else
              "Daily V3 email accepted by SMTP; delivery ledger marked sent.")
    except Exception:
        if not started:
            with main.db() as conn:
                conn.execute(f"DELETE FROM {ledger} WHERE day = %s AND digest = %s AND status = 'pending'",
                             (day, digest))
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
