"""Unstop discovery only; API timestamps are not independent vacancy verification."""
import os
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit
import requests

# RapidAPI gateway mapping is provisional until the one-credit smoke test passes.
HOST = "unstop-api-by-api-sh.p.rapidapi.com"
PATH = "/unstop/v1/search"


def clean(value, limit=1500):
    return value[:limit] if isinstance(value, str) else ""


def parse(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("Unexpected Unstop response")
    rows = {}
    now = datetime.now(timezone.utc)
    for item in payload["items"]:
        if not isinstance(item, dict) or item.get("type") not in ("jobs", "internships"):
            continue
        if item.get("registrations_open") is not True:
            continue
        ident = str(item.get("id") or "")
        url = clean(item.get("url"))
        try:
            u = urlsplit(url)
            if (u.scheme != "https" or u.hostname not in ("unstop.com", "www.unstop.com")
                    or u.username or u.password or u.port not in (None, 443)
                    or not u.path.startswith(("/jobs/", "/internships/"))):
                continue
            deadline = datetime.fromisoformat(clean(item.get("registration_end")).replace("Z", "+00:00"))
            if deadline.tzinfo is None or deadline <= now:
                continue
        except (ValueError, TypeError):
            continue
        title, company = clean(item.get("title")), clean(item.get("organisation"))
        if not ident.isdigit() or not title or not company:
            continue
        locations = item.get("locations")
        rows.setdefault(ident, {"id": ident, "title": title, "company": company,
            "url": url, "type": item["type"],
            "location": ", ".join(clean(x) for x in locations if isinstance(x, str))[:1500] if isinstance(locations,list) else "",
            "reported_approved_at": clean(item.get("approved_at"),100),
            "reported_updated_at": clean(item.get("updated_at"),100),
            "registration_end": deadline.isoformat(),
            "status": "Unverified Unstop discovery candidate; original posting timestamp and employer unconfirmed"})
    return list(rows.values())


def collect(http_get=requests.get):
    if os.getenv("UNSTOP_ENABLED") != "1":
        return {"status":"disabled","candidates":[]}
    key = (os.getenv("RAPIDAPI_KEY") or "").strip()
    if not key:
        return {"status":"missing RAPIDAPI_KEY","candidates":[]}
    try:
        response = http_get("https://" + HOST + PATH,
            headers={"x-rapidapi-key":key,"x-rapidapi-host":HOST},
            params={"type":"jobs","status":"open","sort":"latest","posted_within_days":2,
                    "page":1,"fresh":"1"},
            timeout=(5,60),allow_redirects=False)
        if response.status_code != 200:
            return {"status":f"HTTP {response.status_code}","candidates":[]}
        payload = response.json()
        return {"status":"ok","candidates":parse(payload),
                "credits_used":payload.get("credits_used"),
                "reported_total":payload.get("total")}
    except (requests.RequestException, ValueError, TypeError):
        return {"status":"request or response failed","candidates":[]}


def write_audit(directory, day, result):
    path = directory / f"unstop-audit-{day.isoformat()}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Unstop status:",result["status"],"; discovery candidates:",len(result["candidates"]))
