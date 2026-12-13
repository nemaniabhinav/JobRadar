"""V3 report: reviewed employer registry plus fresh structured ATS evidence."""
import json
import os
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from html import unescape
from concurrent.futures import ThreadPoolExecutor
import main

def plain(value):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()

def extract_evidence(description):
    # Preserve verbatim sentences; never infer a numeric amount or deadline.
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
        data = main.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")["jobs"]
        return [(j["title"], j["location"]["name"], j["absolute_url"], j.get("first_published"), j.get("content")) for j in data]
    if kind == "lever":
        data = main.get(f"https://api.lever.co/v0/postings/{board}?mode=json")
        return [(j["text"], j.get("categories", {}).get("location"), j["hostedUrl"], None,
                 (j.get("descriptionPlain") or "") + "\n" + "\n".join(x.get("content", "") for x in j.get("lists", []))) for j in data]
    if kind == "ashby":
        data = main.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}")["jobs"]
        return [(j["title"], j.get("location"), j["jobUrl"], j.get("publishedAt"), j.get("descriptionHtml") or j.get("descriptionPlain")) for j in data if j.get("isListed") is not False]
    raise ValueError("Unsupported source")

def verified_rows(source, employer):
    # Registry entries must be independently reviewed by an operator.
    if not all(employer.get(k) for k in ("company", "official_careers_url", "reviewed_at")):
        raise ValueError("Incomplete employer evidence")
    reviewed = datetime.fromisoformat(employer["reviewed_at"])
    now = datetime.now(main.IST)
    if reviewed.tzinfo is None or not now - timedelta(days=90) <= reviewed <= now:
        raise ValueError("Employer review expired")
    if urlsplit(employer["official_careers_url"]).scheme != "https":
        raise ValueError("Invalid evidence URL")
    rows = []
    for title, location, url, posted, description in board_records(source):
        if not title or not location or not description or not main.TECH_MATCH.search(title) or main.NON_TECH.search(title):
            continue
        evidence = extract_evidence(description)
        if evidence["eligibility"] == "Not disclosed":
            continue
        # Ambiguous deadlines are excluded rather than interpreted.
        if evidence["deadline"] != "Not disclosed":
            continue
        if re.search(r"applications? (?:are )?closed|no longer accepting applications", plain(description), re.I):
            continue
        rows.append(dict(company=employer["company"], title=title, location=location, url=url,
                         source=source, posted=posted or "Not disclosed",
                         employer_evidence_url=employer["official_careers_url"], **evidence))
    return rows

def generate():
    registry = json.loads(os.environ.get("VERIFIED_EMPLOYER_BOARDS", "{}"))
    if not registry:
        raise RuntimeError("No independently reviewed employer boards configured; refusing misleading report")
    candidates = []
    failures = []
    for source, employer in registry.items():
        try:
            candidates.extend(verified_rows(source, employer))
        except Exception as exc:
            failures.append(f"{source}: {type(exc).__name__}")
    if failures:
        raise RuntimeError("Source verification incomplete: " + ", ".join(failures))
    cap = int(os.getenv("MAX_APPLICATION_CHECKS", "150"))
    if cap < 1 or len(candidates) > cap:
        raise RuntimeError("Verification capacity exceeded; refusing partial report")
    accepted = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for row, ok in zip(candidates, pool.map(main.application_available, [r["url"] for r in candidates])):
            if ok:
                row.update(verified_at=datetime.now(main.IST).isoformat(),
                           verification_status="Verified employer and open vacancy")
                accepted.append(row)
    day = datetime.now(main.IST).date()
    path = main.REPORTS / f"{day:%d-%m-%Y}.xlsx"
    main.dated_verified_workbook(day, accepted).save(path)
    print(f"Candidates: {len(candidates)}; reachable: {len(accepted)}; excluded: {len(candidates)-len(accepted)}")
    return path

if __name__ == "__main__":
    generate()
