import unittest
from datetime import date
from main import dated_verified_workbook

class VerifiedExportTests(unittest.TestCase):
    def row(self):
        return dict(company="Example", title="Software Engineer", location="India",
                    url="https://jobs.lever.co/example/123", source="lever:example",
                    employer_evidence_url="https://example.com/careers",
                    verified_at="2026-12-13T12:00:00+00:00",
                    eligibility="Bachelor degree",
                    verification_status="Verified employer and open vacancy")

    def test_empty(self):
        w = dated_verified_workbook(date(2026, 12, 13), [])
        self.assertEqual(w.sheetnames, ["13-12-2026"])
        self.assertEqual(w.active.max_row, 1)

    def test_unverified(self):
        r = self.row()
        r["verification_status"] = "Reachable"
        self.assertEqual(dated_verified_workbook(date.today(), [r]).active.max_row, 1)

    def test_missing_eligibility(self):
        r = self.row()
        r["eligibility"] = "Not verified"
        self.assertEqual(dated_verified_workbook(date.today(), [r]).active.max_row, 1)

    def test_duplicate(self):
        r = self.row()
        duplicate = dict(r, url=r["url"] + "?utm_source=test")
        w = dated_verified_workbook(date.today(), [r, duplicate])
        self.assertEqual(w.active.max_row, 2)

    def test_insecure_url(self):
        r = self.row()
        r["url"] = "http://example.com/job"
        self.assertEqual(dated_verified_workbook(date.today(), [r]).active.max_row, 1)

if __name__ == "__main__":
    unittest.main()
