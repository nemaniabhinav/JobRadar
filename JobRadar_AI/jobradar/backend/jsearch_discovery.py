"""Quota-bounded JSearch discovery. API data is not independent verification."""
import json
import os
from urllib.parse import urlsplit
import requests

HOST = "jsearch.p.rapidapi.com"

def clean(value, limit=3000):
    return value[:limit] if isinstance(value, str) else ""

def safe_url(value):
    try:
        p = urlsplit(value)
        return isinstance(value, str) and len(value) <= 3000 and p.scheme == "https" and bool(p.hostname) and not p.username and not p.password and p.port in (None, 443)
    except (ValueError, TypeError, AttributeError):
        return False

def is_linkedin(url):
    if not safe_url(url):
        return False
    p = urlsplit(url)
    return (p.hostname == "linkedin.com" or p.hostname.endswith(".linkedin.com")) and p.path.startswith("/jobs/view/")

def candidates(payload):
    if not isinstance(payload, dict) or payload.get("status") != "OK":
        raise ValueError("Invalid JSearch response")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError("Invalid JSearch jobs schema")
    rows = {}
    for job in data["jobs"]:
        if not isinstance(job, dict):
            continue
        ident = clean(job.get("job_id"), 500)
        if not ident or not clean(job.get("job_title")) or not clean(job.get("employer_name")):
            continue
        options = job.get("apply_options")
        options = options if isinstance(options, list) else []
        links = [job.get("job_apply_link")] + [x.get("apply_link") for x in options if isinstance(x, dict)]
        links = list(dict.fromkeys(x for x in links if safe_url(x)))
        if not links:
            continue
        linkedin = [x for x in links if is_linkedin(x)]
        rows.setdefault(ident, {
            "id": ident, "title": clean(job.get("job_title")),
            "company": clean(job.get("employer_name")),
            "country": clean(job.get("job_country"), 100),
            "location": clean(job.get("job_location")),
            "reported_posted_utc": clean(job.get("job_posted_at_datetime_utc"), 100),
            "reported_age": clean(job.get("job_posted_at"), 100),
            "publisher": clean(job.get("job_publisher"), 200),
            "employment_type": clean(job.get("job_employment_type"), 100),
            "remote": job.get("job_is_remote") is True,
            "links": links, "linkedin_links": linkedin,
            "status": "Unverified discovery candidate"
        })
    return list(rows.values())

def collect(http_get=requests.get):
    # Opt-in until quota and overage policy are confirmed. No automatic retries.
    if os.getenv("JSEARCH_ENABLED") != "1":
        return {"status": "disabled", "candidates": []}
    key = (os.getenv("RAPIDAPI_KEY") or "").strip()
    if not key:
        return {"status": "missing RAPIDAPI_KEY", "candidates": []}
    if (os.getenv("RAPIDAPI_HOST") or HOST).strip() != HOST:
        return {"status": "invalid RAPIDAPI_HOST", "candidates": []}
    rows = {}
    searches = []
    try:
        pages = max(1, min(5, int(os.getenv('JSEARCH_PAGES','1'))))
        # Keep the same maximum total page budget; dedicate pages to student
        # and technical roles rather than exhausting the budget on one query.
        plan = [("jobs in India via LinkedIn", min(pages,2))]
        if pages > 2:
            plan.append(("software engineering internships freshers India via LinkedIn", min(pages-2,2)))
        if pages > 4:
            plan.append(("AI machine learning data science internships India via LinkedIn",1))
        for query, count in plan:
            response = http_get("https://" + HOST + "/search-v2",
                headers={"x-rapidapi-key": key, "x-rapidapi-host": HOST},
                params={"query":query,"country":"in","language":"en",
                        "date_posted":"3days","num_pages":count},
                timeout=(5,30),allow_redirects=False)
            if response.status_code != 200:
                return {"status":f"HTTP {response.status_code}","candidates":list(rows.values()),"searches":searches}
            found = candidates(response.json())
            searches.append({"query":query,"pages":count,"candidate_count":len(found)})
            for row in found:
                previous = rows.setdefault(row["id"],row)
                if previous is not row:
                    for field in ("links","linkedin_links"):
                        previous[field] = list(dict.fromkeys(previous[field]+row[field]))
        return {"status":"ok","candidates":list(rows.values()),"searches":searches}
    except (requests.RequestException, ValueError, TypeError):
        return {"status":"request or response failed","candidates":list(rows.values()),"searches":searches}


def annotate(rows, audit, source_for_url, vacancy_key):
    """Match exact ATS vacancy IDs, never company/title fuzzy matches."""
    index = {}
    for c in audit["candidates"]:
        for url in c["links"]:
            source = source_for_url(url)
            if source:
                key = vacancy_key({"source": source, "url": url})
                index.setdefault(key, []).append(c)
    count = 0
    for row in rows:
        matched = index.get(vacancy_key(row), [])
        row["discovery_source"] = "Employer ATS"
        if matched:
            row["discovery_source"] = "JSearch"
            if any(c["linkedin_links"] for c in matched):
                row["discovery_source"] = "LinkedIn via JSearch"
                count += 1
            for c in matched:
                c["status"] = "Matched independently verified ATS vacancy"
                c["verified_ats_url"] = row["url"]
                c["verified_ats_posted"] = row["posted"]
    audit["verified_total"] = len(rows)
    audit["verified_linkedin_matches"] = count
    audit["verified_linkedin_percent"] = round(100 * count / len(rows), 2) if rows else 0
    return rows

def write_audit(directory, day, audit):
    path = directory / f"jsearch-audit-{day.isoformat()}.json"
    path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    print("JSearch status:", audit["status"], "; candidates:", len(audit["candidates"]),
          "; verified LinkedIn matches:", audit["verified_linkedin_matches"])
