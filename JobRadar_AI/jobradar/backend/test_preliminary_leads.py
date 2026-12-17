import tempfile
import unittest
from datetime import date
from pathlib import Path
import preliminary_leads as p
import verified_report as v

class PreliminaryTests(unittest.TestCase):
    def test_combines_distinct_india_leads_without_upgrading_evidence(self):
        day=date(2026,12,15)
        js={"candidates":[{"company":"Example","title":"Engineer","location":"India","country":"IN",
            "status":"Unverified discovery candidate","reported_posted_utc":"2026-12-15T10:00:00Z",
            "linkedin_links":["https://www.linkedin.com/jobs/view/123"]}]}
        us={"candidates":[{"company":"Example","title":"Engineer","location":"India",
            "url":"https://unstop.com/jobs/example-123","reported_approved_at":"2026-12-15T10:00:00Z"},
            {"company":"Other","title":"Intern","location":"Delhi","url":"https://unstop.com/jobs/other-456",
            "reported_approved_at":"2026-12-15T10:00:00Z"},
            {"company":"Old","title":"Intern","location":"India","url":"https://unstop.com/jobs/old-789",
            "reported_approved_at":"2026-12-01T10:00:00Z","reported_updated_at":"2026-12-15T10:00:00Z"}]}
        rows=p.build(day,js,us,[],v.published_in_window,v.india_location)
        self.assertEqual(len(rows),2)
        self.assertTrue(all(r["status"]==p.STATUS for r in rows))
        with tempfile.TemporaryDirectory() as tmp:
            path=p.write(Path(tmp),day,rows)
            self.assertEqual(p.read(path),rows)
        self.assertEqual(len(p.build(day,js,us,[{"company":"Example","title":"Engineer","location":"India"}],v.published_in_window,v.india_location)),1)

    def test_socialtap_announcement_is_not_verified_vacancy(self):
        day=date(2026,12,15)
        empty={"candidates":[]}
        post={"id":"123","url":"https://www.linkedin.com/feed/update/urn:li:activity:123","published_at":"2026-12-15T10:00:00Z"}
        rows=p.build(day,empty,empty,[],v.published_in_window,v.india_location,socialtap={"candidates":[post,post]})
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["company"],"Not confirmed")
        self.assertIn("NOT vacancy",rows[0]["timestamp_kind"])
        with tempfile.TemporaryDirectory() as tmp:
            path=p.write(Path(tmp),day,rows)
            self.assertEqual(p.read(path),rows)

    def test_unstop_explicit_gmt_offset_is_normalized_without_promoting_approval(self):
        day=date(2026,12,16)
        empty={"candidates":[]}
        base={"company":"Example","title":"Intern","location":"India",
              "url":"https://unstop.com/internships/example-123"}
        candidates=[dict(base,reported_approved_at="2026-12-16 12:53:14 GMT+0530"),
                    dict(base,company="Naive",reported_approved_at="2026-12-16 12:53:14"),
                    dict(base,company="Old",reported_approved_at="2026-12-14 12:53:14 GMT+0530",
                         reported_updated_at="2026-12-16T07:00:00Z")]
        rows=p.build(day,empty,{"candidates":candidates},[],v.published_in_window,v.india_location)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["reported_at"],"2026-12-16T12:53:14+05:30")
        self.assertEqual(rows[0]["status"],p.STATUS)
        self.assertIn("original publication unconfirmed",rows[0]["timestamp_kind"])


    def test_public_search_65_leads_and_excel(self):
        import json
        import os
        from unittest.mock import patch
        from openpyxl import load_workbook
        day=date(2026,12,18)
        base={"company":"Fixture","title":"Intern","location":"India","country":"India",
              "platform":"LinkedIn","url":"https://getfirsthire.com/jobs/fixture",
              "reported_at":"2026-12-18T14:00:00+05:30","eligibility":"Undergraduate",
              "pay":"Not disclosed","open_evidence":"Source reported open",
              "original_url":"https://in.linkedin.com/jobs/view/123"}
        approved=[dict(base,company=f"Fixture {i}",url=f"https://getfirsthire.com/jobs/fixture-{i}") for i in range(65)]
        bad=[dict(approved[0]),dict(base,company="Old",reported_at="2026-12-16T14:00:00+05:30"),
             dict(base,company="Unsafe",url="https://example.invalid/jobs/abc"),
             dict(base,company="Foreign",location="Europe",country="France"),
             dict(base,company="Naive",reported_at="2026-12-18T14:00:00")]
        with tempfile.TemporaryDirectory() as tmp:
            manifest=Path(tmp)/"public-search-leads.json"
            manifest.write_text(json.dumps({"day":day.isoformat(),"rows":approved+bad}))
            with patch.object(p,"PUBLIC_MANIFEST",manifest),patch.dict(os.environ,{"JOBRADAR_PUBLIC_SEARCH_ENABLED":"1"}):
                rows=p.build(day,{"candidates":[]},{"candidates":[]},[],v.published_in_window,v.india_location)
                self.assertEqual(len(rows),65)
                self.assertTrue(all(r["status"]==p.STATUS for r in rows))
                path=p.write(tmp,day,rows)
                self.assertEqual(p.read(path),rows)
                workbook=p.workbook_path(tmp,day)
                p.validate_workbook(workbook,rows,day)
                wb=load_workbook(workbook)
                try:
                    self.assertEqual(wb.active.max_row,66)
                    self.assertEqual(wb.active["E2"].hyperlink.target,rows[0]["url"])
                    self.assertEqual(wb.active["M2"].hyperlink.target,base["original_url"])
                finally: wb.close()
                manifest.write_text(json.dumps({"day":"2026-12-17","rows":approved}))
                self.assertEqual(p.public_search_rows(day,v.published_in_window,v.india_location,[],[]),[])
