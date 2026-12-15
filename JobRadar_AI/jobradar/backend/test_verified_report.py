import unittest
from unittest.mock import patch
from datetime import datetime
import verified_report as v

class EvidenceTests(unittest.TestCase):
    def test_explicit_evidence(self):
        r = v.extract_evidence("<p>Bachelor degree required.</p><p>Salary INR 50000.</p>")
        self.assertEqual(r["eligibility"], "Bachelor degree required.")
        self.assertEqual(r["salary"], "Salary INR 50000.")
        self.assertEqual(r["deadline"], "Not disclosed")

    def test_ashby_last_publication_is_not_original_date(self):
        with patch.object(v.main, "get", return_value={"jobs":[{"title":"Accountant","location":"India","jobUrl":"https://jobs.ashbyhq.com/example/123","publishedAt":"2026-12-15T10:00:00Z","descriptionPlain":"Bachelor degree"}]}):
            self.assertIsNone(v.board_records("ashby:example")[0][3])

    def test_greenhouse_detail_requires_original_date(self):
        now=datetime.now(v.main.IST).isoformat()
        base={"id":123,"title":"Accountant","location":{"name":"India"},"absolute_url":"https://job-boards.greenhouse.io/acme/jobs/123","content":"Bachelor degree required.","updated_at":now}
        detail=dict(base,first_published=now)
        with patch.object(v.main,"get",side_effect=[{"jobs":[base]},detail]) as get:
            self.assertEqual(v.board_records("greenhouse:acme")[0][3],now)
            self.assertEqual(get.call_count,2)
        with patch.object(v.main,"get",side_effect=[{"jobs":[base]},base]):
            self.assertEqual(v.board_records("greenhouse:acme"),[])
        with patch.object(v.main,"get",return_value={"jobs":[dict(detail,application_deadline="2000-01-01T00:00:00Z")]}):
            self.assertEqual(v.board_records("greenhouse:acme"),[])

    def test_reporting_cutoff_uses_ist(self):
        from datetime import timezone, date
        with self.assertRaises(RuntimeError):
            v.assert_reporting_cutoff(datetime(2026,12,15,12,29,59,tzinfo=timezone.utc))
        self.assertEqual(v.assert_reporting_cutoff(datetime(2026,12,15,12,30,tzinfo=timezone.utc)),date(2026,12,15))
        with self.assertRaises(ValueError):
            v.assert_reporting_cutoff(datetime(2026,12,15,18,0))

    def test_missing_evidence(self):
        self.assertEqual(v.extract_evidence("Join our team.")["eligibility"], "Not disclosed")

    def test_empty_registry(self):
        with patch.object(v, "discover", return_value={}):
            with self.assertRaises(RuntimeError):
                v.generate()

    def test_expired_review(self):
        with self.assertRaises(ValueError):
            v.verified_rows("lever:example", dict(company="Example", official_careers_url="https://example.com/careers", reviewed_at="2000-01-01T00:00:00+00:00"))

    def test_closed_and_missing_eligibility(self):
        employer = dict(company="Example", official_careers_url="https://example.com/careers", reviewed_at=datetime.now(v.main.IST).isoformat(), board_evidence_url="https://jobs.lever.co/example")
        records = [("Software Engineer", "India", "https://jobs.lever.co/example/1", None, "Bachelor degree. Applications are closed"),
                   ("Software Engineer", "India", "https://jobs.lever.co/example/2", None, "Join us")]
        with patch.object(v, "board_records", return_value=records):
            self.assertEqual(v.verified_rows("lever:example", employer), [])

    def test_official_careers_url_rejects_credentials_and_unsafe_ports(self):
        base = dict(company="Example",
                    reviewed_at=datetime.now(v.main.IST).isoformat(),
                    board_evidence_url="https://jobs.lever.co/example")
        for url in ("http://example.com/careers",
                    "https://user@example.com/careers",
                    "https://example.com:8443/careers",
                    "https:///careers"):
            with self.subTest(url=url):
                employer = dict(base, official_careers_url=url)
                with self.assertRaises(ValueError):
                    v.verified_rows("lever:example", employer)

    def test_nontech_vacancy_not_excluded(self):
        employer = dict(company="Example", official_careers_url="https://example.com/careers",
                        reviewed_at=datetime.now(v.main.IST).isoformat(),
                        board_evidence_url="https://jobs.lever.co/example")
        records = [("Accountant", "India", "https://jobs.lever.co/example/1",
                    "2026-12-15T10:00:00Z", "Bachelor degree required.")]
        with patch.object(v, "board_records", return_value=records):
            self.assertEqual(len(v.verified_rows("lever:example", employer)), 1)

    def test_geography_does_not_assume_remote_india(self):
        self.assertTrue(v.eligible_geography({"location": "Bengaluru"}))
        self.assertFalse(v.eligible_geography({"location": "New York"}))
        self.assertFalse(v.explicit_india_remote("Remote", "Work from anywhere."))
        self.assertTrue(v.explicit_india_remote("Remote", "Work remotely from India."))
        self.assertFalse(v.explicit_india_remote("Remote", "Work remotely from India. Applicants based in India are not eligible."))

    def test_incomplete_employer_evidence_is_rejected(self):
        with self.assertRaises(ValueError):
            v.verified_rows("lever:example", None)

if __name__ == "__main__":
    unittest.main()
