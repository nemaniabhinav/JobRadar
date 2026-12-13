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


if __name__ == "__main__":
    unittest.main()
