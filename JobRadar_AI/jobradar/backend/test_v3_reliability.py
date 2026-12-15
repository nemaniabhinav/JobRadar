import os
import tempfile
import unittest
from datetime import datetime, date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import requests
import verified_report as v
import daily_report as d


class ReliabilityTests(unittest.TestCase):
    def row(self, url="https://job-boards.greenhouse.io/anthropic/jobs/123", day=None):
        return dict(company="Anthropic", title="Software Engineer", location="India",
                    url=url, source="greenhouse:anthropic", eligibility="Bachelor degree",
                    posted=(datetime.combine(day or datetime.now(v.main.IST).date(), datetime.min.time(), tzinfo=v.main.IST) + timedelta(hours=17)).isoformat(),
                    deadline="Not disclosed", employer_evidence_url="https://www.anthropic.com/careers/jobs",
                    verified_at=datetime.now(v.main.IST).isoformat(),
                    verification_status="Verified employer and open vacancy")

    def response(self, status, body=b"Apply to this job"):
        result = Mock(status_code=status)
        result.__enter__ = Mock(return_value=result)
        result.__exit__ = Mock(return_value=False)
        result.iter_content.return_value = iter([body])
        return result

    def test_exact_publication_window(self):
        day = date(2026,12,15)
        for value, expected in [("2026-12-14T12:30:00Z", True), ("2026-12-14T12:29:59Z", False), ("2026-12-15T12:29:59Z", True), ("2026-12-15T12:30:00Z", False), ("2026-12-15", False), (None, False)]:
            self.assertEqual(v.published_in_window(value, day), expected)

    def test_workbook_rejects_missing_naive_and_old_timestamp(self):
        day = date(2026,12,15)
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)):
            for timestamp in (None, "2026-12-15", "2026-12-14T12:29:59Z", "2026-12-15T12:30:00Z"):
                row = self.row(day=day)
                row["posted"] = timestamp
                with self.assertRaisesRegex(ValueError, "posting timestamp"):
                    v.write_validated(day,[row])

    def test_history_filters_prior_day_and_canonicalizes_alias(self):
        import vacancy_history as h
        day = date(2026,12,15)
        first = self.row()
        alias = self.row("https://boards.greenhouse.io/anthropic/jobs/123?utm_source=x")
        self.assertEqual(h.identity(first,v.vacancy_key),h.identity(alias,v.vacancy_key))
        conn = Mock()
        conn.execute.return_value.fetchone.side_effect = [{"report_day":date(2026,12,14)}, None]
        other = self.row("https://boards.greenhouse.io/anthropic/jobs/124")
        self.assertEqual(h.exclude_prior(conn,day,[alias,other],v.vacancy_key),[other])

    def test_history_claim_rejects_conflict(self):
        import vacancy_history as h
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = None
        with self.assertRaisesRegex(RuntimeError,"already claimed"):
            h.claim(conn,date(2026,12,15),[self.row()],v.vacancy_key)

    def test_duplicate_provider_aliases_and_tracking(self):
        rows = [self.row(), self.row("https://boards.greenhouse.io/anthropic/jobs/123?utm_source=x"),
                self.row("https://job-boards.greenhouse.io/anthropic/jobs/124")]
        self.assertEqual(len(v.unique_rows(rows)), 2)

    def test_retries_then_success(self):
        with patch.object(v.requests, "get", side_effect=[
                requests.Timeout(), self.response(429), self.response(200)]) as get, \
                patch.object(v.time, "sleep") as sleep:
            self.assertTrue(v.check_application(self.row()))
            self.assertEqual(get.call_count, 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_exhausted_retries_fail_closed(self):
        with patch.object(v.requests, "get", side_effect=requests.Timeout), patch.object(v.time, "sleep"):
            with self.assertRaises(RuntimeError):
                v.check_application(self.row())

    def test_closed_expired_redirect_and_unsafe(self):
        for status, body in [(404,b""),(410,b""),(302,b""),(200,b"This job has expired")]:
            with self.subTest(status=status), patch.object(v.requests,"get",return_value=self.response(status,body)):
                self.assertFalse(v.check_application(self.row()))
        with patch.object(v.requests,"get") as get:
            self.assertFalse(v.check_application(self.row("https://evil.example/anthropic/jobs/123")))
            get.assert_not_called()

    def test_inconclusive_not_treated_as_closed(self):
        with patch.object(v.requests,"get",return_value=self.response(403)):
            with self.assertRaises(RuntimeError):
                v.check_application(self.row())

    def test_missing_core_source_fails_after_retries(self):
        with patch.object(v,"discover",return_value={"greenhouse:anthropic":{"company":"Anthropic"}}) as discover, \
                patch.object(v.time,"sleep"):
            with self.assertRaises(RuntimeError):
                v.discover_core()
            self.assertEqual(discover.call_count,3)

    def test_workbook_roundtrip_and_atomic_recovery(self):
        day = date(2026,12,13)
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)):
            path = v.write_validated(day,[self.row(day=day)])
            self.assertEqual(v.validate_workbook(path,day,1),1)
            before = path.read_bytes()
            with patch.object(v,"validate_workbook",side_effect=ValueError("bad")):
                with self.assertRaises(ValueError):
                    v.write_validated(day,[])
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(list(Path(tmp).glob("*.xlsx")),[path])

    def test_end_to_end_deduplicates_and_excludes_closed(self):
        rows = [self.row(), self.row("https://boards.greenhouse.io/anthropic/jobs/123"),
                self.row("https://job-boards.greenhouse.io/anthropic/jobs/999")]
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)), \
                patch.object(v,"verified_rows",return_value=rows), \
                patch.object(v,"check_application",side_effect=lambda r: not r["url"].endswith("999")):
            path=v.generate({"greenhouse:anthropic":{}})
            self.assertEqual(v.validate_workbook(path,datetime.now(v.main.IST).date()),1)

    def test_end_to_end_failure_writes_no_report(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)), \
                patch.object(v,"verified_rows",return_value=[self.row()]), \
                patch.object(v,"check_application",side_effect=RuntimeError("network")):
            with self.assertRaises(RuntimeError):
                v.generate({"greenhouse:anthropic":{}})
            self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_delivery_attachment(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)):
            path=v.write_validated(date(2026,12,13),[self.row(day=date(2026,12,13))])
            msg=d.message_for(path,"sender@example.org","recipient@example.org")
            self.assertEqual(next(msg.iter_attachments()).get_payload(decode=True),path.read_bytes())

    def test_delivery_stale_report_is_rejected(self):
        with patch.object(d.main,"db") as db:
            with self.assertRaises(RuntimeError):
                d.deliver(Path("01-01-2000.xlsx"))
            db.assert_not_called()

    def test_delivery_duplicate_and_uncertain_claim(self):
        for state in ("sent","pending"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(v.main,"REPORTS",Path(tmp)), \
                    patch.dict(os.environ,{"DATABASE_URL":"mock","SMTP_HOST":"mock",
                        "SMTP_USER":"sender@example.org","SMTP_PASSWORD":"mock","REPORT_TO":"recipient@example.org"}), \
                    patch.object(d.main,"db") as db, patch.object(d.smtplib,"SMTP_SSL") as smtp:
                path=v.write_validated(datetime.now(v.main.IST).date(),[self.row()])
                conn=db.return_value.__enter__.return_value
                conn.execute.return_value.fetchone.side_effect=[None,{"status":state}]
                if state=="pending":
                    with self.assertRaises(RuntimeError):
                        d.deliver(path)
                else:
                    d.deliver(path)
                smtp.assert_not_called()


    def test_test_delivery_requires_explicit_authorization(self):
        with patch.dict(os.environ, {"JOBRADAR_DELIVERY_TEST": ""}), patch.object(d.main,"db") as db:
            with self.assertRaises(RuntimeError):
                d.deliver(Path("01-01-2000.xlsx"),test_delivery=True)
            db.assert_not_called()

    def test_test_delivery_success_uses_isolated_ledger(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)), \
                patch.dict(os.environ,{"DATABASE_URL":"mock","SMTP_HOST":"mock",
                    "SMTP_USER":"sender@example.org","SMTP_PASSWORD":"mock","REPORT_TO":"recipient@example.org",
                    "JOBRADAR_DELIVERY_TEST":"1"}), \
                patch.object(d.main,"db") as db, patch.object(d.smtplib,"SMTP_SSL") as smtp:
            day=datetime.now(v.main.IST).date()
            path=v.write_validated(day,[self.row()])
            conn=db.return_value.__enter__.return_value
            conn.execute.return_value.fetchone.return_value={"day":day}
            client=smtp.return_value.__enter__.return_value
            client.send_message.return_value={}
            d.deliver(path,test_delivery=True)
            msg=client.send_message.call_args.args[0]
            self.assertTrue(msg["Subject"].startswith("[TEST]"))
            self.assertEqual(next(msg.iter_attachments()).get_payload(decode=True),path.read_bytes())
            for call in conn.execute.call_args_list:
                self.assertIn("v3_delivery_test",call.args[0])
            self.assertIn("SET status = 'sent'",conn.execute.call_args.args[0])

    def test_ambiguous_smtp_failure_keeps_pending_test_claim(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)), \
                patch.dict(os.environ,{"DATABASE_URL":"mock","SMTP_HOST":"mock",
                    "SMTP_USER":"sender@example.org","SMTP_PASSWORD":"mock","REPORT_TO":"recipient@example.org",
                    "JOBRADAR_DELIVERY_TEST":"1"}), \
                patch.object(d.main,"db") as db, patch.object(d.smtplib,"SMTP_SSL") as smtp:
            day=datetime.now(v.main.IST).date()
            path=v.write_validated(day,[self.row()])
            conn=db.return_value.__enter__.return_value
            conn.execute.return_value.fetchone.return_value={"day":day}
            smtp.return_value.__enter__.return_value.send_message.side_effect=OSError("connection lost")
            with self.assertRaises(OSError):
                d.deliver(path,test_delivery=True)
            self.assertFalse(any("DELETE" in c.args[0] or "SET status" in c.args[0]
                                 for c in conn.execute.call_args_list))


    def test_resend_delivery_uses_existing_configuration_and_attachment(self):
        import base64
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)), \
                patch.dict(os.environ,{"DATABASE_URL":"mock","RESEND_API_KEY":"mock",
                    "REPORT_TO":"recipient@example.org","JOBRADAR_DELIVERY_TEST":"1",
                    "SMTP_HOST":"","REPORT_FROM":""},clear=True), \
                patch.object(d.main,"db") as db, patch.object(d.requests,"post") as post, \
                patch.object(d.smtplib,"SMTP_SSL") as smtp:
            day=datetime.now(v.main.IST).date()
            path=v.write_validated(day,[self.row()])
            conn=db.return_value.__enter__.return_value
            conn.execute.return_value.fetchone.return_value={"day":day}
            post.return_value.status_code=200
            post.return_value.json.return_value={"id":"mock-email"}
            d.deliver(path,test_delivery=True)
            payload=post.call_args.kwargs["json"]
            self.assertTrue(payload["subject"].startswith("[TEST]"))
            self.assertEqual(payload["to"],["recipient@example.org"])
            self.assertEqual(base64.b64decode(payload["attachments"][0]["content"]),path.read_bytes())
            self.assertEqual(post.call_args.kwargs["headers"]["Idempotency-Key"],
                             f"jobradar-v3-test-{day.isoformat()}")
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            smtp.assert_not_called()
            self.assertIn("SET status = 'sent'",conn.execute.call_args.args[0])

    def test_resend_rejection_never_marks_sent_or_retries(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.main,"REPORTS",Path(tmp)), \
                patch.dict(os.environ,{"DATABASE_URL":"mock","RESEND_API_KEY":"mock",
                    "REPORT_TO":"recipient@example.org","JOBRADAR_DELIVERY_TEST":"1"},clear=True), \
                patch.object(d.main,"db") as db, patch.object(d.requests,"post") as post:
            day=datetime.now(v.main.IST).date()
            path=v.write_validated(day,[self.row()])
            conn=db.return_value.__enter__.return_value
            conn.execute.return_value.fetchone.return_value={"day":day}
            post.return_value.status_code=403
            with self.assertRaisesRegex(RuntimeError,"HTTP 403"):
                d.deliver(path,test_delivery=True)
            post.assert_called_once()
            self.assertFalse(any("SET status" in c.args[0] or "DELETE" in c.args[0]
                                 for c in conn.execute.call_args_list))


if __name__ == "__main__":
    unittest.main()
