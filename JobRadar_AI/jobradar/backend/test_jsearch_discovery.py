import unittest
from unittest.mock import Mock, patch
import os
import jsearch_discovery as j

class JSearchTests(unittest.TestCase):
    def job(self):
        return {"status":"OK","data":{"jobs":[{"job_id":"a","job_title":"Accountant",
            "employer_name":"Example","job_country":"IN",
            "job_posted_at_datetime_utc":"2026-12-15T11:00:00Z",
            "job_apply_link":"https://www.linkedin.com/jobs/view/123",
            "apply_options":[{"apply_link":"https://boards.greenhouse.io/example/jobs/456"}]}]}}

    def test_disabled_does_not_use_quota(self):
        get=Mock()
        with patch.dict(os.environ,{"JSEARCH_ENABLED":"0"}):
            self.assertEqual(j.collect(get)["status"],"disabled")
        get.assert_not_called()

    def test_one_page_and_fixed_host(self):
        get=Mock()
        get.return_value.status_code=200
        get.return_value.json.return_value=self.job()
        with patch.dict(os.environ,{"JSEARCH_ENABLED":"1","RAPIDAPI_KEY":"mock","RAPIDAPI_HOST":j.HOST}):
            result=j.collect(get)
        self.assertEqual(len(result["candidates"]),1)
        self.assertEqual(get.call_args.kwargs["params"]["num_pages"],1)
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_five_page_budget_diversifies_queries_and_deduplicates(self):
        get=Mock()
        get.return_value.status_code=200
        get.return_value.json.return_value=self.job()
        with patch.dict(os.environ,{"JSEARCH_ENABLED":"1","RAPIDAPI_KEY":"mock","RAPIDAPI_HOST":j.HOST,"JSEARCH_PAGES":"5"}):
            result=j.collect(get)
        params=[c.kwargs["params"] for c in get.call_args_list]
        self.assertEqual(sum(p["num_pages"] for p in params),5)
        self.assertEqual(len({p["query"] for p in params}),3)
        self.assertEqual(len(result["candidates"]),1)

    def test_budget_stops_after_rate_limit(self):
        get=Mock()
        ok=Mock(status_code=200)
        ok.json.return_value=self.job()
        get.side_effect=[ok,Mock(status_code=429)]
        with patch.dict(os.environ,{"JSEARCH_ENABLED":"1","RAPIDAPI_KEY":"mock","RAPIDAPI_HOST":j.HOST,"JSEARCH_PAGES":"5"}):
            result=j.collect(get)
        self.assertEqual(result["status"],"HTTP 429")
        self.assertEqual(get.call_count,2)
        self.assertEqual(len(result["candidates"]),1)

    def test_unsafe_host_rejected(self):
        get=Mock()
        with patch.dict(os.environ,{"JSEARCH_ENABLED":"1","RAPIDAPI_KEY":"mock","RAPIDAPI_HOST":"evil.example"}):
            self.assertEqual(j.collect(get)["status"],"invalid RAPIDAPI_HOST")
        get.assert_not_called()
        self.assertFalse(j.is_linkedin("https://linkedin.com.evil.example/jobs/view/123"))

    def test_missing_key_uses_no_credits(self):
        get=Mock()
        with patch.dict(os.environ,{"JSEARCH_ENABLED":"1","RAPIDAPI_KEY":" ","RAPIDAPI_HOST":j.HOST}):
            self.assertEqual(j.collect(get)["status"],"missing RAPIDAPI_KEY")
        get.assert_not_called()

    def test_rate_limit_no_retry(self):
        get=Mock()
        get.return_value.status_code=429
        with patch.dict(os.environ,{"JSEARCH_ENABLED":"1","RAPIDAPI_KEY":"mock","RAPIDAPI_HOST":j.HOST}):
            self.assertEqual(j.collect(get)["status"],"HTTP 429")
        get.assert_called_once()

    def test_candidate_is_not_verified_without_ats_match(self):
        audit={"status":"ok","candidates":j.candidates(self.job())}
        self.assertEqual(j.annotate([],audit,lambda _:None,lambda r:r["url"]),[])
        self.assertEqual(audit["verified_linkedin_matches"],0)
        self.assertEqual(audit["candidates"][0]["status"],"Unverified discovery candidate")

    def test_exact_match_uses_ats_date_not_api_date(self):
        audit={"status":"ok","candidates":j.candidates(self.job())}
        url="https://boards.greenhouse.io/example/jobs/456"
        row={"source":"greenhouse:example","url":url,"posted":"2026-12-15T10:00:00Z"}
        j.annotate([row],audit,lambda u:"greenhouse:example" if u==url else None,lambda r:r["url"])
        self.assertEqual(row["discovery_source"],"LinkedIn via JSearch")
        self.assertEqual(audit["candidates"][0]["verified_ats_posted"],row["posted"])
        self.assertEqual(audit["verified_linkedin_matches"],1)

if __name__=="__main__":
    unittest.main()
