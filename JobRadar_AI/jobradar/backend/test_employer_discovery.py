import unittest
from unittest.mock import Mock
from employer_discovery import discover, matches, source_for_url


class EmployerDiscoveryTests(unittest.TestCase):
    def test_exact_ats_board_link_is_evidence(self):
        response = Mock(status_code=200)
        response.text = '<a href="https://jobs.lever.co/acme/123">Jobs</a>'
        result = discover(
            [("Acme", "https://acme.example/careers", "lever:acme")],
            http_get=Mock(return_value=response),
        )
        self.assertIn("lever:acme", result)
        self.assertEqual(result["lever:acme"]["board_evidence_url"],
                         "https://jobs.lever.co/acme/123")

    def test_missing_or_unrelated_link_is_rejected(self):
        response = Mock(status_code=200)
        response.text = '<a href="https://jobs.lever.co/other/123">Jobs</a>'
        result = discover(
            [("Acme", "https://acme.example/careers", "lever:acme")],
            http_get=Mock(return_value=response),
        )
        self.assertEqual(result, {})

    def test_non_200_is_rejected(self):
        response = Mock(status_code=302, text='<a href="https://jobs.lever.co/acme">Jobs</a>')
        result = discover(
            [("Acme", "https://acme.example/careers", "lever:acme")],
            http_get=Mock(return_value=response),
        )
        self.assertEqual(result, {})

    def test_host_and_slug_must_match(self):
        self.assertTrue(matches("https://jobs.ashbyhq.com/openai/role", "ashby:openai"))
        self.assertFalse(matches("https://evil.example/openai", "ashby:openai"))
        self.assertFalse(matches("https://jobs.ashbyhq.com/openai-typo/role", "ashby:openai"))
        self.assertFalse(matches("http://jobs.ashbyhq.com/openai/role", "ashby:openai"))

    def test_malformed_source_is_rejected(self):
        self.assertFalse(matches("https://jobs.lever.co/acme/1", "unknown:acme"))
        self.assertFalse(matches("not a url", "lever:acme"))

    def test_provider_and_slug_are_discovered_from_official_link(self):
        response = Mock(status_code=200)
        response.text = (
            '<a href="https://jobs.ashbyhq.com/acme-team">Careers</a>'
            '<a href="https://untrusted.example/acme">Other</a>'
            '<a href="http://jobs.lever.co/insecure">Bad</a>'
        )
        result = discover(
            [("Acme", "https://acme.example/careers")],
            http_get=Mock(return_value=response),
        )
        self.assertEqual(list(result), ["ashby:acme-team"])
        self.assertEqual(result["ashby:acme-team"]["company"], "Acme")

    def test_source_extraction_rejects_unknown_hosts_and_bad_schemes(self):
        self.assertEqual(
            source_for_url("https://boards.greenhouse.io/acme/jobs/123"),
            "greenhouse:acme"
        )
        self.assertIsNone(source_for_url("https://example.com/acme"))
        self.assertIsNone(source_for_url("http://jobs.lever.co/acme"))

    def test_self_closing_iframe_is_discovered(self):
        response = Mock(status_code=200)
        response.text = '<iframe src="https://jobs.ashbyhq.com/acme-team" />'
        result = discover(
            [("Acme", "https://acme.example/careers")],
            http_get=Mock(return_value=response),
        )
        self.assertIn("ashby:acme-team", result)

    def test_ambiguous_board_linked_by_multiple_employers_is_rejected(self):
        response = Mock(status_code=200)
        response.text = '<a href="https://jobs.lever.co/shared-board/123">Jobs</a>'
        result = discover(
            [
                ("Acme", "https://acme.example/careers"),
                ("Beta", "https://beta.example/careers"),
                ("Gamma", "https://gamma.example/careers"),
            ],
            http_get=Mock(return_value=response),
        )
        self.assertEqual(result, {})

    def test_ats_urls_with_credentials_or_nonstandard_ports_are_rejected(self):
        self.assertIsNone(source_for_url("https://user@jobs.lever.co/acme"))
        self.assertIsNone(source_for_url("https://jobs.lever.co:8443/acme"))
        self.assertIsNone(source_for_url("https://jobs.lever.co:444/acme"))


    def test_greenhouse_embed_uses_explicit_board_token(self):
        url = "https://boards.greenhouse.io/embed/job_board?for=acme-team"
        self.assertEqual(source_for_url(url), "greenhouse:acme-team")
        self.assertTrue(matches(url, "greenhouse:acme-team"))
        response = Mock(status_code=200, text=f'<iframe src="{url}"></iframe>')
        self.assertEqual(list(discover([("Acme", "https://acme.example/careers")],
                                        http_get=Mock(return_value=response))),
                         ["greenhouse:acme-team"])

    def test_greenhouse_embed_missing_or_ambiguous_token_is_rejected(self):
        base = "https://boards.greenhouse.io/embed/job_board"
        for url in (base, base+"?for=", base+"?for=acme&for=other",
                    base+"?for=../other", base+"?for=internal",
                    "https://boards.greenhouse.io/embed/job_app?token=123"):
            with self.subTest(url=url):
                self.assertIsNone(source_for_url(url))

if __name__ == "__main__":
    unittest.main()
