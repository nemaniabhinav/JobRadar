import unittest
from unittest.mock import Mock, patch
from datetime import datetime, timedelta, timezone
import unstop_discovery as u

def sample():
    return {"id":123,"type":"jobs","title":"Accountant","organisation":"Example",
        "url":"https://unstop.com/jobs/example-123","registrations_open":True,
        "registration_end":(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
        "updated_at":"2026-12-15T10:00:00Z","locations":["India"]}

class UnstopTests(unittest.TestCase):
    def test_disabled(self):
        get=Mock()
        with patch.dict("os.environ",{"UNSTOP_ENABLED":"0"}):
            self.assertEqual(u.collect(get)["status"],"disabled")
        get.assert_not_called()

    def test_one_call_no_extra_filters(self):
        get=Mock()
        get.return_value.status_code=200
        get.return_value.json.return_value={"items":[sample(),sample()],"credits_used":1}
        with patch.dict("os.environ",{"UNSTOP_ENABLED":"1","RAPIDAPI_KEY":"mock"}):
            result=u.collect(get)
        self.assertEqual(len(result["candidates"]),1)
        self.assertIn("Unverified",result["candidates"][0]["status"])
        get.assert_called_once()
        self.assertNotIn("payment",get.call_args.kwargs["params"])
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_closed_expired_and_wrong_host(self):
        self.assertEqual(u.parse({"items":[dict(sample(),registrations_open=False),
            dict(sample(),registration_end="2000-01-01T00:00:00Z"),
            dict(sample(),url="https://example.com/jobs/fake")]}),[])

    def test_quota_no_retry(self):
        get=Mock()
        get.return_value.status_code=429
        with patch.dict("os.environ",{"UNSTOP_ENABLED":"1","RAPIDAPI_KEY":"mock"}):
            self.assertEqual(u.collect(get)["status"],"HTTP 429")
        get.assert_called_once()

if __name__=="__main__":
    unittest.main()
