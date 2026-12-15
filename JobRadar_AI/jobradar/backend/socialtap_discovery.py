"""Publicly indexed LinkedIn hiring announcements; not verified vacancies."""
import os
import re
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
import requests

URL = "https://socialtap.dev/v1/linkedin/search_posts"
HIRE = re.compile(r"\b(?:hiring|job openings?|vacanc(?:y|ies)|recruiting|internship|apply now|join our team)\b", re.I)
INDIA = re.compile(r"\b(?:India|Bengaluru|Bangalore|Hyderabad|Mumbai|Pune|Chennai|Delhi|Noida|Gurugram|Gurgaon|Kolkata|Ahmedabad|Kochi|Coimbatore|Visakhapatnam|Vijayawada)\b", re.I)

def clean(s,limit=1000):
    return s[:limit] if isinstance(s,str) else ""

def post_id(url):
    try:
        u=urlsplit(url)
        if u.scheme!="https" or u.hostname not in ("linkedin.com","www.linkedin.com") or u.username or u.password or u.port not in (None,443):
            return None
        if u.path.startswith("/feed/update/urn:li:activity:"):
            return re.fullmatch(r"/feed/update/urn:li:activity:(\d+)/?",u.path).group(1)
        if u.path.startswith("/posts/"):
            m=re.search(r"-activity-(\d+)(?:-|/|$)",u.path)
            return m.group(1) if m else None
    except (ValueError,TypeError,AttributeError):
        pass
    return None

def parse(payload, end=None):
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),list):
        raise ValueError("Invalid search response")
    end=end or datetime.now(timezone.utc)
    out={}
    for item in payload["data"]:
        if not isinstance(item,dict) or item.get("type")!="post" or item.get("platform")!="linkedin":
            continue
        post=item.get("post")
        if not isinstance(post,dict):
            continue
        ident=post_id(post.get("url") or item.get("url") or item.get("matched_url") or "")
        if not ident:
            continue
        excerpt=clean(post.get("text") or item.get("snippet"))
        if not HIRE.search(excerpt) or not INDIA.search(excerpt):
            continue
        if "post.published_at" in (item.get("approximate_fields") or []):
            continue
        stamp=clean(post.get("published_at"),100)
        try:
            dt=datetime.fromisoformat(stamp.replace("Z","+00:00"))
            if dt.tzinfo is None or not end-timedelta(days=1)<=dt<end:
                continue
        except (ValueError,TypeError):
            continue
        # No personal contact details or inferred employer names are exported.
        out.setdefault(ident,{"id":ident,"url":"https://www.linkedin.com/feed/update/urn:li:activity:"+ident,
            "published_at":dt.isoformat(),"status":"Unverified hiring announcement; vacancy freshness and eligibility not confirmed"})
    return list(out.values())

def collect(http_get=requests.get,end=None):
    if os.getenv("SOCIALTAP_ENABLED")!="1":
        return {"status":"disabled","candidates":[]}
    key=(os.getenv("SOCIALTAP_API_KEY") or "").strip()
    if not key:
        return {"status":"missing SOCIALTAP_API_KEY","candidates":[]}
    try:
        cutoff=end or datetime.now(timezone.utc)
        query=f'"hiring" India {cutoff.strftime("%B %Y")}'
        response=http_get(URL,headers={"x-api-key":key},
            params={"query":query,"country":"IN","fill":"false"},
            timeout=(5,60),allow_redirects=False)
        if response.status_code!=200:
            return {"status":f"HTTP {response.status_code}","candidates":[]}
        payload=response.json()
        meta=payload.get("meta") or {}
        return {"status":"ok","returned_posts":len(payload["data"]),
                "credits_charged":meta.get("credits_charged"),"credits_remaining":meta.get("credits_remaining"),
                "candidates":parse(payload,end)}
    except (requests.RequestException,ValueError,TypeError,KeyError,AttributeError):
        return {"status":"request or response failed","candidates":[]}

def write_audit(directory,day,result):
    path=directory/f"socialtap-audit-{day.isoformat()}.json"
    path.write_text(json.dumps(result,indent=2),encoding="utf-8")
    return path
