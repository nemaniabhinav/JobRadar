import unittest
from unittest.mock import Mock
from employer_discovery import discover, matches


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


if __name__ == "__main__":
    unittest.main()
