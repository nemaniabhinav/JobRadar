import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock

os.environ["REPORT_DIR"] = tempfile.mkdtemp()
import main


class VerificationTests(unittest.TestCase):
    def test_freshness(self):
        now = datetime.now(timezone.utc)
        for hours, expected in [(1, True), (24, True), (25, False), (-1, False)]:
            row = {"posted": (now-timedelta(hours=hours)).isoformat(),
                   "status": "Listed in official feed"}
            self.assertEqual(main.posted_in_window(row, now), expected)

    def test_unknown_and_inactive(self):
        now = datetime.now(timezone.utc)
        self.assertFalse(main.posted_in_window({"posted": "", "status": "Listed in official feed"}, now))
        self.assertFalse(main.posted_in_window({"posted": (now-timedelta(hours=1)).isoformat(), "status": "Inactive"}, now))

    def test_canonical_url(self):
        self.assertEqual(main.canonical_url("https://jobs.ashbyhq.com/a/b?utm_source=x#top"),
                         "https://jobs.ashbyhq.com/a/b")

    @patch("main.requests.get")
    def test_untrusted_host(self, get):
        self.assertFalse(main.application_available("https://example.org/job"))
        get.assert_not_called()

    @patch("main.requests.get")
    def test_application_status(self, get):
        response = get.return_value.__enter__.return_value
        url = "https://jobs.ashbyhq.com/a/b"
        response.status_code = 404
        self.assertFalse(main.application_available(url))
        response.status_code = 200
        response.iter_content.return_value = iter([b"this job is no longer available"])
        self.assertFalse(main.application_available(url))
        response.iter_content.return_value = iter([b"Apply for this job"])
        self.assertTrue(main.application_available(url))

    @patch.dict(os.environ, {
        "GREENHOUSE_BOARDS": "unverified-manual-board",
        "LEVER_BOARDS": "unverified-manual-lever",
        "ASHBY_BOARDS": "unverified-manual-ashby"
    })
    @patch("main.discover")
    def test_sources_use_only_automatically_verified_employers(self, discover):
        discover.return_value = {
            "lever:acme": {
                "company": "Acme",
                "official_careers_url": "https://acme.example/careers",
                "board_evidence_url": "https://jobs.lever.co/acme",
                "reviewed_at": datetime.now(timezone.utc).isoformat()
            },
            "lever:other": {
                "company": "Other",
                "official_careers_url": "https://other.example/careers",
                "board_evidence_url": "https://jobs.lever.co/not-other",
                "reviewed_at": datetime.now(timezone.utc).isoformat()
            }
        }
        rows = list(main.sources())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "lever")
        self.assertEqual(rows[0][1]["company"], "Acme")
        self.assertEqual(rows[0][1]["board"], "acme")

    @patch("main.db")
    @patch("main.collect")
    def test_empty_usable_batch_does_not_mark_existing_jobs_inactive(
        self, collect, db
    ):
        connection = MagicMock()
        db.return_value.__enter__.return_value = connection
        collect.return_value = [
            ("Acme", "", "India", "https://jobs.lever.co/acme/123",
             "", "Listed in official feed")
        ]

        main.scan_source(("lever", {
            "board": "acme",
            "company": "Acme"
        }))

        executed = connection.execute.call_args_list
        statements = [entry.args[0] for entry in executed]
        parameters = [entry.args[1] for entry in executed if len(entry.args) > 1]
        self.assertTrue(any(
            "existing jobs retained" in str(values)
            for values in parameters
        ))
        self.assertFalse(any(
            "UPDATE jobs SET status = 'Inactive'" in statement
            for statement in statements
        ))

    @patch("main.get")
    def test_collect_rejects_listing_from_another_ats_board(self, get):
        get.return_value = [
            {"text": "Software Engineer", "categories": {"location": "India"},
             "hostedUrl": "https://jobs.lever.co/acme/123"},
            {"text": "Fake listing", "categories": {"location": "India"},
             "hostedUrl": "https://jobs.lever.co/other/456"}
        ]
        rows = list(main.collect("lever", {
            "board": "acme", "company": "Acme"
        }))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "Acme")
        self.assertEqual(rows[0][3], "https://jobs.lever.co/acme/123")


if __name__ == "__main__":
    unittest.main()
