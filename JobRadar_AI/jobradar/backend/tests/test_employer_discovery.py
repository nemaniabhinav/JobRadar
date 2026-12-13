"""Offline tests for fail-closed employer-to-ATS discovery."""
import unittest
from unittest.mock import Mock

from employer_discovery import discover, matches, source_for_url


class EmployerDiscoveryTests(unittest.TestCase):
    def test_recognizes_only_supported_https_ats_hosts(self):
        self.assertEqual(
            source_for_url("https://boards.greenhouse.io/acme/jobs/123"),
            "greenhouse:acme",
        )
        self.assertEqual(
            source_for_url("https://jobs.lever.co/acme/123"),
            "lever:acme",
        )
        self.assertEqual(
            source_for_url("https://jobs.ashbyhq.com/acme/123"),
            "ashby:acme",
        )
        for url in (
            "http://boards.greenhouse.io/acme",
            "https://boards.greenhouse.io.evil.test/acme",
            "https://user:pass@jobs.lever.co/acme",
            "https://jobs.ashbyhq.com:444/acme",
            "https://example.com/acme",
            "https://jobs.lever.co/",
        ):
            with self.subTest(url=url):
                self.assertIsNone(source_for_url(url))

    def test_matches_exact_provider_and_board(self):
        self.assertTrue(matches(
            "https://boards.greenhouse.io/acme/jobs/1",
            "greenhouse:acme",
        ))
        self.assertFalse(matches(
            "https://boards.greenhouse.io/other/jobs/1",
            "greenhouse:acme",
        ))
        self.assertFalse(matches(
            "https://jobs.lever.co/acme/1",
            "greenhouse:acme",
        ))

    def test_discovers_only_direct_official_page_links(self):
        response = Mock(
            status_code=200,
            text=(
                '<a href="https://jobs.lever.co/acme">Jobs</a>'
                '<a href="https://example.com/acme">Other</a>'
            ),
        )
        get = Mock(return_value=response)
        result = discover(
            seeds=[("Acme", "https://acme.example/careers")],
            http_get=get,
        )
        self.assertEqual(list(result), ["lever:acme"])
        evidence = result["lever:acme"]
        self.assertEqual(evidence["company"], "Acme")
        self.assertEqual(
            evidence["official_careers_url"],
            "https://acme.example/careers",
        )
        self.assertEqual(
            evidence["board_evidence_url"],
            "https://jobs.lever.co/acme",
        )
        get.assert_called_once()
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_rejects_non_200_and_redirect_responses(self):
        for status in (301, 302, 403, 404, 500):
            with self.subTest(status=status):
                get = Mock(return_value=Mock(status_code=status, text=""))
                self.assertEqual(
                    discover(
                        seeds=[("Acme", "https://acme.example/careers")],
                        http_get=get,
                    ),
                    {},
                )

    def test_rejects_unverified_and_malformed_careers_urls(self):
        get = Mock()
        for url in (
            "http://acme.example/careers",
            "https://user:pass@acme.example/careers",
            "https://acme.example:444/careers",
        ):
            with self.subTest(url=url):
                self.assertEqual(
                    discover(seeds=[("Acme", url)], http_get=get),
                    {},
                )
        get.assert_not_called()

    def test_rejects_conflicting_employer_claims_for_same_board(self):
        response = Mock(
            status_code=200,
            text='<a href="https://jobs.ashbyhq.com/shared">Jobs</a>',
        )
        result = discover(
            seeds=[
                ("Acme", "https://acme.example/careers"),
                ("OtherCo", "https://other.example/careers"),
            ],
            http_get=Mock(return_value=response),
        )
        self.assertNotIn("ashby:shared", result)

    def test_ignores_network_failures(self):
        import requests

        def fail(*args, **kwargs):
            raise requests.Timeout("offline")

        self.assertEqual(
            discover(
                seeds=[("Acme", "https://acme.example/careers")],
                http_get=fail,
            ),
            {},
        )


    def test_registry_loads_only_valid_candidate_entries(self):
        import json
        import tempfile
        from pathlib import Path
        from employer_discovery import load_registry

        payload = {
            "schema_version": 1,
            "employers": [
                {"company": "Acme", "careers_url": "https://acme.example/careers"},
                {"company": "acme", "careers_url": "https://duplicate.example/jobs"},
                {"company": "", "careers_url": "https://invalid.example/jobs"},
                {"company": "Bad URL", "careers_url": ""},
                "not-an-object",
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(
                load_registry(path),
                [("Acme", "https://acme.example/careers")],
            )

    def test_registry_rejects_unknown_schema_and_malformed_json(self):
        from employer_discovery import load_registry
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry.json"
            path.write_text('{"schema_version": 99, "employers": []}', encoding="utf-8")
            self.assertEqual(load_registry(path), [])
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(load_registry(path), [])


if __name__ == "__main__":
    unittest.main()
