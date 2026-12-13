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

    def test_incomplete_employer_evidence_is_rejected(self):
        with self.assertRaises(ValueError):
            v.verified_rows("lever:example", None)

if __name__ == "__main__":
    unittest.main()
