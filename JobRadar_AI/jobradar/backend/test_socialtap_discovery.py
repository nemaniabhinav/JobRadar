import unittest
from unittest.mock import Mock, patch
from datetime import datetime, timezone
import socialtap_discovery as s

class SocialTapTests(unittest.TestCase):
    def sample(self,stamp="2026-12-15T10:00:00Z",url="https://www.linkedin.com/feed/update/urn:li:activity:123"):
        return {"type":"post","platform":"linkedin","post":{"url":url,"published_at":stamp,"text":"Hiring interns in India"}}

    def test_fresh_only_and_dedup(self):
        end=datetime(2026,12,15,12,30,tzinfo=timezone.utc)
        result=s.parse({"data":[self.sample(),self.sample(url="https://www.linkedin.com/posts/company_hiring-activity-123-abc"),
            self.sample("2026-12-14T12:29:59Z"),self.sample("2026-12-15"),self.sample(url="https://www.linkedin.com/jobs/view/123")]},end)
        self.assertEqual(len(result),1)
        self.assertIn("Unverified",result[0]["status"])

    def test_one_request_no_fill(self):
        get=Mock()
        get.return_value.status_code=200
        get.return_value.json.return_value={"data":[self.sample()],"meta":{"credits_charged":1}}
        with patch.dict("os.environ",{"SOCIALTAP_ENABLED":"1","SOCIALTAP_API_KEY":"mock"}):
            result=s.collect(get,datetime(2026,12,15,12,30,tzinfo=timezone.utc))
        self.assertEqual(len(result["candidates"]),1)
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs["params"]["fill"],"false")
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_disabled_no_credit(self):
        get=Mock()
        with patch.dict("os.environ",{"SOCIALTAP_ENABLED":"0"}):
            self.assertEqual(s.collect(get)["status"],"disabled")
        get.assert_not_called()

    def test_rate_limit_no_retry(self):
        get=Mock()
        get.return_value.status_code=429
        with patch.dict("os.environ",{"SOCIALTAP_ENABLED":"1","SOCIALTAP_API_KEY":"mock"}):
            self.assertEqual(s.collect(get)["status"],"HTTP 429")
        get.assert_called_once()
