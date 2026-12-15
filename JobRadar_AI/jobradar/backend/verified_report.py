"""V3 report: automatically discovered employer ownership plus live ATS evidence."""
import os
import re
import time
import tempfile
import json
from pathlib import Path

import requests
from openpyxl import load_workbook
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from html import unescape
from concurrent.futures import ThreadPoolExecutor

import main
from employer_discovery import discover, matches, source_for_url
import jsearch_discovery
import vacancy_history
import unstop_discovery
import preliminary_leads
import socialtap_discovery


def plain(value):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def extract_evidence(description):
    # Preserve source sentences; never infer salary, eligibility or deadlines.
    lines = [plain(x) for x in re.split(r"</(?:p|li|div)>|<br\s*/?>|\n", description or "", flags=re.I)]
    def find(pattern):
        return " | ".join(x for x in lines if x and re.search(pattern, x, re.I))[:3000] or "Not disclosed"
    return dict(eligibility=find(r"\b(?:degree|bachelor|master|enrolled|graduat\w*|qualification|eligib\w*)\b"),
                experience=find(r"\b(?:years? of experience|years? experience|experience required|no experience)\b"),
                salary=find(r"\b(?:salary|stipend|compensation|pay range)\b"),
                deadline=find(r"\b(?:application deadline|apply by|closing date)\b"))


def board_records(source):
    kind, board = source.split(":", 1)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", board):
        raise ValueError("Invalid board")
    if kind == "greenhouse":
        endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
        data = main.get(endpoint + "?content=true")["jobs"]
        result = []
        day = datetime.now(main.IST).date()
        start = datetime.combine(day, datetime.min.time(), tzinfo=main.IST) + timedelta(hours=18) - timedelta(days=1)
        for j in data:
            posted = j.get("first_published")
            location = (j.get("location") or {}).get("name")
            content = j.get("content")
            # The list endpoint can omit first_published. The documented detail
            # endpoint supplies it. updated_at is a cost-saving prefilter ONLY.
            if not posted:
                try:
                    modified = datetime.fromisoformat(j.get("updated_at","").replace("Z","+00:00"))
                    if modified.tzinfo is None or modified < start:
                        continue
                except (ValueError,TypeError,AttributeError):
                    continue
                if not (india_location(location) or explicit_india_remote(location,content)):
                    continue
                ident = str(j.get("id") or "")
                if not ident.isdigit():
                    continue
                try:
                    detail = main.get(endpoint + "/" + ident)
                except Exception as exc:
                    print("Greenhouse detail unavailable:", type(exc).__name__)
                    continue
                if str(detail.get("id")) != ident:
                    continue
                posted = detail.get("first_published")
                j = detail
                location = (j.get("location") or {}).get("name")
                content = j.get("content")
            if not posted:
                continue
            deadline = j.get("application_deadline")
            if deadline:
                try:
                    closes = datetime.fromisoformat(deadline.replace("Z","+00:00"))
                    if closes.tzinfo is None or closes <= datetime.now(main.IST):
                        continue
                except (ValueError,TypeError,AttributeError):
                    continue
            result.append((j.get("title"),location,j.get("absolute_url"),posted,content))
        return result
    if kind == "lever":
        data = main.get(f"https://api.lever.co/v0/postings/{board}?mode=json")
        return [(j["text"], j.get("categories", {}).get("location"), j["hostedUrl"], None,
                 (j.get("descriptionPlain") or "") + "\n" + "\n".join(x.get("content", "") for x in j.get("lists", []))) for j in data]
    if kind == "ashby":
        data = main.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        # Public Ashby publishedAt means LAST publication, not original publication.
        return [(j["title"], j.get("location"), j["jobUrl"], None, j.get("descriptionHtml") or j.get("descriptionPlain")) for j in data["jobs"] if j.get("isListed") is not False]
    if kind == "smartrecruiters":
        endpoint = f"https://api.smartrecruiters.com/v1/companies/{board}/postings"
        offset = 0
        rows = []
        seen = set()
        while True:
            page = main.get(f"{endpoint}?destination=PUBLIC&limit=100&offset={offset}")
            items = page["content"]
            for item in items:
                ident = str(item["id"])
                if not re.fullmatch(r"[A-Za-z0-9-]+", ident) or ident in seen:
                    continue
                seen.add(ident)
                # Release date may reflect a repost; do not claim original publication.
                detail = main.get(f"{endpoint}/{ident}")
                if detail.get("active") is not True:
                    continue
                loc = detail.get("location") or item.get("location") or {}
                location = ", ".join(str(loc[k]) for k in ("city", "region", "country") if loc.get(k))
                sections = detail.get("jobAd", {}).get("sections", {})
                description = "\n".join(x.get("text", "") for x in sections.values() if isinstance(x, dict))
                rows.append((detail.get("name"), location, detail.get("postingUrl"), None, description))
            offset += len(items)
            if offset >= int(page["totalFound"]):
                return rows
            if not items:
                raise RuntimeError("Incomplete SmartRecruiters pagination")
    if kind == "workable":
        data = main.get(f"https://www.workable.com/api/accounts/{board}?details=true")
        rows = []
        for j in data["jobs"]:
            if j.get("state") not in (None, "published"):
                continue
            location = j.get("location")
            if isinstance(location, dict):
                location = ", ".join(str(location[k]) for k in ("city", "region", "country") if location.get(k))
            if not location:
                location = ", ".join(str(j[k]) for k in ("city", "state", "country") if j.get(k))
            # Public feed does not establish original publication reliably.
            rows.append((j.get("title"), location, j.get("url"), None, j.get("description")))
        return rows
    raise ValueError("Unsupported source")


def verified_rows(source, employer):
    # The official page must itself link to this exact ATS board.
    required = ("company", "official_careers_url", "reviewed_at", "board_evidence_url")
    if not isinstance(employer, dict) or not all(
        isinstance(employer.get(key), str) and employer[key].strip()
        for key in required
    ):
        raise ValueError("Incomplete automatic employer evidence")
    try:
        official = urlsplit(employer["official_careers_url"])
        if (official.scheme.lower() != "https" or not official.hostname
                or official.username or official.password
                or official.port not in (None, 443)):
            raise ValueError("Invalid official careers URL")
    except ValueError as exc:
        raise ValueError("Invalid official careers URL") from exc
    reviewed = datetime.fromisoformat(employer["reviewed_at"])
    now = datetime.now(main.IST)
    if reviewed.tzinfo is None or not now - timedelta(days=90) <= reviewed <= now:
        raise ValueError("Employer evidence expired")
    if not matches(employer["board_evidence_url"], source):
        raise ValueError("Official page does not prove this ATS board")
    rows = []
    for title, location, url, posted, description in board_records(source):
        if not title or not location or not description or not matches(url, source):
            continue
        evidence = extract_evidence(description)
        if evidence["eligibility"] == "Not disclosed":
            continue
        if evidence["deadline"] != "Not disclosed":
            continue
        if re.search(r"applications? (?:are )?closed|no longer accepting applications|position (?:has been|is) filled|job (?:has expired|is no longer available)", plain(description), re.I):
            continue
        rows.append(dict(company=employer["company"], title=title, location=location, url=url,
                         source=source, posted=posted or "Not disclosed",
                         employer_evidence_url=employer["official_careers_url"],
                         india_remote_eligible=explicit_india_remote(location, description), **evidence))
    return rows



# Core sources are a minimum health gate, not a coverage allowlist.
# Every additional live-verified board is included.
CORE_SOURCES = {"greenhouse:anthropic": "Anthropic", "ashby:openai": "OpenAI"}
RETRYABLE = {408, 425, 429, 500, 502, 503, 504}
CLOSED = (b"this job is no longer available", b"job posting not found",
          b"this position has been filled", b"job is no longer accepting",
          b"no longer accepting applications", b"applications are closed",
          b"this job has expired")
HEADERS = ["company", "title", "location", "eligibility", "experience",
           "salary", "posted", "deadline", "source", "url",
           "employer_evidence_url", "verified_at", "verification_status", "discovery_source"]


def discover_core():
    for attempt in range(3):
        found = discover()
        if all(found.get(source, {}).get("company") == name
               for source, name in CORE_SOURCES.items()):
            return found
        if attempt < 2:
            time.sleep(2 ** attempt)
    raise RuntimeError("Core employer ownership could not be confirmed; refusing partial report")


def vacancy_key(row):
    """Collapse known provider aliases without conflating different vacancy IDs."""
    source, url = row["source"], row["url"]
    p = urlsplit(url)
    kind, board = source.split(":", 1)
    path = p.path.rstrip("/")
    if kind == "greenhouse":
        match = re.fullmatch(r"/[^/]+/jobs/([0-9]+)", path)
    elif kind == "ashby":
        match = re.fullmatch(r"/[^/]+/([0-9a-fA-F-]{36})(?:/application)?", path)
    else:
        match = re.fullmatch(r"/[^/]+/([0-9a-fA-F-]{36})(?:/apply)?", path)
    if match:
        return (source.casefold(), match.group(1).lower())
    return (source.casefold(), main.canonical_url(url))


def unique_rows(rows):
    result = {}
    for row in rows:
        result.setdefault(vacancy_key(row), row)
    return list(result.values())


def check_application(row):
    """Retry transient failures; distinguish closure from inconclusive verification."""
    url = row["url"]
    if not matches(url, row["source"]):
        return False
    for attempt in range(3):
        try:
            with requests.get(url, timeout=(5, 12), allow_redirects=False,
                              stream=True) as response:
                status = response.status_code
                if status in (404, 410):
                    return False
                if 300 <= status < 400:
                    return False  # redirects are not accepted or followed
                if status in RETRYABLE:
                    raise requests.HTTPError(f"Transient HTTP {status}")
                if status != 200:
                    raise RuntimeError(f"Application check inconclusive: HTTP {status}")
                body = bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    body.extend(chunk)
                    if len(body) >= 1024 * 1024:
                        break
                if not body:
                    raise requests.ConnectionError("Empty application response")
                return not any(marker in bytes(body).lower() for marker in CLOSED)
        except (requests.Timeout, requests.ConnectionError,
                requests.HTTPError, requests.exceptions.ChunkedEncodingError) as exc:
            if attempt == 2:
                raise RuntimeError("Application check retries exhausted") from exc
            time.sleep(2 ** attempt)
    raise RuntimeError("Application check incomplete")


def validate_workbook(path, day, expected_count=None):
    """Read the saved file back, enforcing the dated, verified, unique export."""
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        if workbook.sheetnames != [day.strftime("%d-%m-%Y")]:
            raise ValueError("Expected exactly one dated worksheet")
        rows = workbook.active.iter_rows(values_only=True)
        if list(next(rows, ())) != HEADERS:
            raise ValueError("Unexpected workbook headers")
        seen = set()
        for values in rows:
            row = dict(zip(HEADERS, values))
            required = ("company", "title", "location", "url", "source",
                        "employer_evidence_url", "verified_at", "eligibility")
            if not all(row.get(k) for k in required):
                raise ValueError("Incomplete workbook row")
            if row["verification_status"] != "Verified employer and open vacancy":
                raise ValueError("Unverified workbook row")
            if row["deadline"] != "Not disclosed" or not matches(row["url"], row["source"]):
                raise ValueError("Unverified deadline or application URL")
            if row["eligibility"].strip().casefold() in ("unknown", "not verified", "not disclosed"):
                raise ValueError("Unverified eligibility")
            if any(isinstance(value, str) and value.startswith("=") for value in values):
                raise ValueError("Unexpected spreadsheet formula")
            if not published_in_window(row.get("posted"), day):
                raise ValueError("Missing or out-of-window original posting timestamp")
            key = vacancy_key(row)
            if key in seen:
                raise ValueError("Duplicate workbook vacancy")
            seen.add(key)
        if expected_count is not None and len(seen) != expected_count:
            raise ValueError("Workbook row count mismatch")
        return len(seen)
    finally:
        workbook.close()


def write_validated(day, accepted):
    """Never overwrite a previously good report with a partial/invalid file."""
    path = main.REPORTS / f"{day:%d-%m-%Y}.xlsx"
    with tempfile.NamedTemporaryFile(dir=main.REPORTS, suffix=".xlsx", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        main.dated_verified_workbook(day, accepted).save(temporary)
        validate_workbook(temporary, day, len(accepted))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def published_in_window(value, day):
    """Only timezone-aware provider publication timestamps qualify."""
    try:
        published = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if published.tzinfo is None:
            return False
        end = datetime.combine(day, datetime.min.time(), tzinfo=main.IST) + timedelta(hours=18)
        return end - timedelta(days=1) <= published < end
    except (ValueError, TypeError, AttributeError):
        return False


def india_location(location):
    return bool(re.search(r"\b(?:India|Bengaluru|Bangalore|Hyderabad|Mumbai|Pune|Chennai|Delhi|Noida|Gurugram|Gurgaon|Kolkata|Ahmedabad|Kochi|Coimbatore|Visakhapatnam|Vijayawada|Thiruvananthapuram)\b", location or "", re.I))


def explicit_india_remote(location, description):
    # Foreign/remote vacancies need a positive location-specific eligibility statement.
    # A generic "remote" or "global team" is not evidence of India eligibility.
    text = plain(description)
    if re.search(r"\b(?:not available|not eligible|excluded|except)\b[^.]{0,60}\bIndia\b|\bIndia\b[^.]{0,60}\b(?:excluded|not eligible|not available)\b", text, re.I):
        return False
    return bool(re.search(r"\bremote\b", location or "", re.I) and
                re.search(r"\b(?:remote (?:from|in)|work remotely from|applicants based in|candidates based in|hire in|hiring in)\s+India\b", text, re.I))


def eligible_geography(row):
    return india_location(row.get("location")) or row.get("india_remote_eligible") is True


def assert_reporting_cutoff(now=None):
    now = now or datetime.now(main.IST)
    if now.tzinfo is None:
        raise ValueError('Reporting clock must be timezone-aware')
    local = now.astimezone(main.IST)
    if local.hour < 18:
        raise RuntimeError('Production report must not start before 18:00 IST')
    return local.date()


def generate(registry=None):
    # Discover on every run. A missing or unconfirmed link never enters the registry.
    day = assert_reporting_cutoff() if os.getenv('JOBRADAR_ENFORCE_CUTOFF') == '1' else datetime.now(main.IST).date()
    registry = discover_core() if registry is None else registry
    if not registry:
        raise RuntimeError("No employer-to-ATS ownership links could be confirmed; refusing report")
    candidates = []
    failures = []
    coverage = []
    for source, employer in registry.items():
        try:
            rows = verified_rows(source, employer)
            candidates.extend(rows)
            coverage.append({'source':source,'company':employer.get('company',source),'eligible_evidence_rows':len(rows),'original_window_rows':sum(published_in_window(r.get('posted'),day) for r in rows),'india_eligible_window_rows':sum(published_in_window(r.get('posted'),day) and eligible_geography(r) for r in rows)})
        except Exception as exc:
            failures.append(f"{source}: {type(exc).__name__}")
    if os.getenv('JOBRADAR_COVERAGE_AUDIT') == '1':
        (main.REPORTS / f'coverage-audit-{day.isoformat()}.json').write_text(json.dumps({'report_day':day.isoformat(),'board_count':len(registry),'boards':coverage,'failures':failures},indent=2),encoding='utf-8')
    if failures:
        raise RuntimeError("Source verification incomplete: " + ", ".join(failures))
    candidates = [row for row in candidates if published_in_window(row.get('posted'), day)]
    candidates = [row for row in candidates if eligible_geography(row)]
    original_count = len(candidates)
    candidates = unique_rows(candidates)
    print(f"Fresh candidates requiring verification: {len(candidates)}")
    accepted = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for row, ok in zip(candidates, pool.map(check_application, candidates)):
            if ok:
                row.update(verified_at=datetime.now(main.IST).isoformat(),
                           verification_status="Verified employer and open vacancy")
                accepted.append(row)
    audit = jsearch_discovery.collect()
    if vacancy_history.enabled():
        with main.db() as conn:
            accepted = vacancy_history.exclude_prior(conn, day, accepted, vacancy_key)
    jsearch_discovery.annotate(accepted, audit, source_for_url, vacancy_key)
    accepted.sort(key=lambda row: (not india_location(row["location"]), row["discovery_source"] != "LinkedIn via JSearch"))
    unstop_audit = unstop_discovery.collect()
    if unstop_audit["status"] != "disabled":
        unstop_discovery.write_audit(main.REPORTS, day, unstop_audit)
    if os.getenv('JOBRADAR_PRELIMINARY_ENABLED') == '1':
        cutoff = datetime.combine(day, datetime.min.time(), tzinfo=main.IST) + timedelta(hours=18)
        social_audit = socialtap_discovery.collect(end=cutoff)
        if social_audit['status'] != 'disabled':
            socialtap_discovery.write_audit(main.REPORTS, day, social_audit)
        print('SocialTap status:',social_audit['status'],'; hiring post leads:',len(social_audit['candidates']))
        leads = preliminary_leads.build(day, audit, unstop_audit, accepted, published_in_window, india_location, socialtap=social_audit)
        if vacancy_history.enabled():
            with main.db() as conn:
                leads = vacancy_history.exclude_prior(conn, day, leads, preliminary_leads.key)
        preliminary_leads.write(main.REPORTS, day, leads)
    path = write_validated(day, accepted)
    if audit["status"] != "disabled":
        jsearch_discovery.write_audit(main.REPORTS, day, audit)
    print(f"Discovered boards: {len(registry)}; candidates: {len(candidates)}; reachable: {len(accepted)}; excluded: {len(candidates)-len(accepted)}; duplicates removed: {original_count-len(candidates)}")
    return path


if __name__ == "__main__":
    generate()
