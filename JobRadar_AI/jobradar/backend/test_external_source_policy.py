import unittest

from external_source_policy import integration_status, require_enabled


class ExternalSourcePolicyTests(unittest.TestCase):
    def test_linkedin_is_not_scraped_without_authorized_api(self):
        status = integration_status()["linkedin"]
        self.assertFalse(status["collection_enabled"])
        self.assertEqual(status["method"], "official_api_only")
        with self.assertRaises(RuntimeError):
            require_enabled("linkedin")

    def test_unstop_requires_documented_api_or_permission(self):
        status = integration_status()["unstop"]
        self.assertFalse(status["collection_enabled"])
        with self.assertRaises(RuntimeError):
            require_enabled("unstop")

    def test_policy_copy_cannot_mutate_registry(self):
        status = integration_status()
        status["linkedin"]["collection_enabled"] = True
        self.assertFalse(
            integration_status()["linkedin"]["collection_enabled"]
        )

    def test_unknown_source_fails_closed(self):
        with self.assertRaises(ValueError):
            require_enabled("unknown")


if __name__ == "__main__":
    unittest.main()
