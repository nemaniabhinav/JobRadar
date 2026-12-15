import os
import json
import hashlib
import re
import time
import smtplib
import threading
import hmac

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta, date
from zoneinfo import ZoneInfo
from email.message import EmailMessage
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import requests
import psycopg

from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import Response
from apscheduler.schedulers.background import BackgroundScheduler
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from employer_discovery import discover, matches


IST = ZoneInfo("Asia/Kolkata")

REPORTS = Path(
    os.getenv(
        "REPORT_DIR",
        "/tmp/reports" if os.getenv("VERCEL") else "/reports"
    )
)

REPORTS.mkdir(parents=True, exist_ok=True)

LOCK = threading.Lock()

EXCEL_TYPE = (
    "application/vnd.openxmlformats-officedocument."
    "spreadsheetml.sheet"
)

TECH = re.compile(
    r"engineer|developer|software|data|machine learning|"
    r"artificial intelligence|\bai\b|devops|security|cloud|"
    r"technical|qa\b|product|research|analyst|intern|"
    r"frontend|backend|full.stack",
    re.I
)


# DATABASE CONNECTION

def db():
    return psycopg.connect(
        os.environ["DATABASE_URL"],
        row_factory=dict_row
    )


def init():
    for i in range(30):
        try:
            with db() as c:
                c.execute("""
                    CREATE TABLE IF NOT EXISTS jobs (
                        id TEXT PRIMARY KEY,
                        company TEXT,
                        title TEXT,
                        location TEXT,
                        url TEXT,
                        source TEXT,
                        posted TEXT,
                        first_seen TIMESTAMPTZ DEFAULT now(),
                        last_seen TIMESTAMPTZ DEFAULT now(),
                        status TEXT,
                        reported DATE
                    )
                """)

                c.execute("""
                    CREATE TABLE IF NOT EXISTS health (
                        source TEXT PRIMARY KEY,
                        status TEXT,
                        checked TIMESTAMPTZ DEFAULT now()
                    )
                """)

                c.execute("""
                    CREATE TABLE IF NOT EXISTS reports (
                        day DATE PRIMARY KEY,
                        path TEXT,
                        delivered BOOLEAN DEFAULT FALSE,
                        content BYTEA
                    )
                """)

                c.execute("""
                    ALTER TABLE reports
                    ADD COLUMN IF NOT EXISTS content BYTEA
                """)

            return

        except psycopg.OperationalError:
            time.sleep(2)

    raise RuntimeError("Database unavailable")


# HELPER FUNCTIONS

def norm(s):
    return re.sub(
        r"[^a-z0-9]+", " ", s.lower()
    ).strip()


def canonical_url(url):
    p = urlsplit(url)
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query)
                             if not k.lower().startswith("utm_")
                             and k.lower() not in ("ref", "source", "gh_src")))
    return urlunsplit((p.scheme.lower(), p.netloc.lower(),
                       p.path.rstrip("/"), query, ""))


def get(url):
    for attempt in range(3):
        try:
            r = requests.get(
                url,
                timeout=(5, 20),
                headers={
                    "User-Agent":
                    "JobRadar/1.0 (public job feed reader)"
                }
            )

            r.raise_for_status()
            return r.json()

        except requests.HTTPError as e:
            if (
                e.response.status_code
                not in (429, 500, 502, 503, 504)
                or attempt == 2
            ):
                raise

            time.sleep(2 ** attempt)

        except (
            requests.Timeout,
            requests.ConnectionError
        ):
            if attempt == 2:
                raise

            time.sleep(2 ** attempt)


# JOB SOURCES

def sources():
    """Discover employer-owned ATS boards from official careers pages only.

    Environment board lists and arbitrary scraper configuration are deliberately
    not trusted as employer evidence. A source enters collection only when the
    official employer careers page links to the exact recognized ATS board.
    """
    for source, evidence in discover().items():
        try:
            kind, board = source.split(":", 1)
        except ValueError:
            continue
        if not matches(evidence.get("board_evidence_url", ""), source):
            continue
        yield kind, {
            "board": board,
            "company": evidence["company"],
            "official_careers_url": evidence["official_careers_url"],
            "board_evidence_url": evidence["board_evidence_url"],
            "reviewed_at": evidence["reviewed_at"],
        }


# JOB COLLECTION

def collect(kind, config):
    """Collect only listings whose URL belongs to the proven employer board."""
    board = config["board"]
    company = config["company"]
    source = f"{kind}:{board}"

    if kind == "greenhouse":
        data = get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")
        jobs = data.get("jobs", [])
        for job in jobs:
            url = job.get("absolute_url", "")
            if not matches(url, source):
                continue
            yield (
                company, job.get("title", ""),
                (job.get("location") or {}).get("name", ""),
                url, job.get("first_published") or "",
                "Listed in official feed"
            )

    elif kind == "lever":
        jobs = get(f"https://api.lever.co/v0/postings/{board}?mode=json")
        for job in jobs:
            url = job.get("hostedUrl", "")
            if not matches(url, source):
                continue
            yield (
                company, job.get("text", ""),
                (job.get("categories") or {}).get("location", ""),
                url, "", "Listed in official feed"
            )

    elif kind == "ashby":
        data = get(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        for job in data.get("jobs", []):
            url = job.get("jobUrl", "")
            if not matches(url, source):
                continue
            yield (
                company, job.get("title", ""),
                job.get("location", ""), url,
                job.get("publishedAt", ""),
                "Listed in official feed"
            )

    else:
        raise ValueError("Unsupported or unverified source type")


# SCAN INDIVIDUAL SOURCE

def scan_source(item):

    kind, b = item

    name = kind + ":" + b["board"]

    try:

        rows = list(collect(kind, b))
        if not rows:
            # An empty board is not evidence that every previously seen job closed.
            # Keep prior rows unchanged and report the empty response explicitly.
            with db() as c:
                c.execute("""
                    INSERT INTO health(source, status)
                    VALUES(%s, %s)
                    ON CONFLICT(source)
                    DO UPDATE SET status = excluded.status, checked = now()
                """, (name, "OK: 0 listings; existing jobs retained"))
            return

        with db() as c:

            batch = []
            scan_started = datetime.now(timezone.utc)

            for (
                company,
                title,
                loc,
                url,
                posted,
                status
            ) in rows:

                if not title.strip():
                    continue


                if urlsplit(url).scheme != "https":
                    continue

                key = hashlib.sha256(
                    "|".join(
                        [norm(company), canonical_url(url)]
                    ).encode()
                ).hexdigest()

                batch.append((
                    key,
                    company,
                    title,
                    loc,
                    url,
                    name,
                    posted,
                    status
                ))

            # An apparently successful feed with no usable listings is not
            # evidence that previously collected vacancies have closed.
            if not batch:
                c.execute("""
                    INSERT INTO health(source, status)
                    VALUES(%s, %s)
                    ON CONFLICT(source)
                    DO UPDATE SET status = excluded.status, checked = now()
                """, (name, "OK: 0 usable listings; existing jobs retained"))
                return

            with c.cursor() as cur:

                cur.executemany("""
                    INSERT INTO jobs (
                        id, company, title, location,
                        url, source, posted, status
                    )
                    VALUES (
                        %s, %s, %s, %s,
                        %s, %s, %s, %s
                    )
                    ON CONFLICT(id)
                    DO UPDATE SET
                        last_seen = now(),
                        url = excluded.url,
                        status = excluded.status,
                        posted = excluded.posted,
                        company = excluded.company,
                        title = excluded.title,
                        location = excluded.location
                """, batch)

            c.execute("""
                UPDATE jobs SET status = 'Inactive'
                WHERE source = %s AND last_seen < %s
            """, (name, scan_started))

            c.execute("""
                INSERT INTO health(source, status)
                VALUES(%s, %s)
                ON CONFLICT(source)
                DO UPDATE SET
                    status = excluded.status,
                    checked = now()
            """, (
                name,
                f"OK: {len(rows)} listings"
            ))

    except Exception as e:

        error = "ERROR: " + type(e).__name__

        if (
            isinstance(e, requests.HTTPError)
            and e.response is not None
        ):
            error += " " + str(e.response.status_code)

        with db() as c:

            c.execute("""
                INSERT INTO health(source, status)
                VALUES(%s, %s)
                ON CONFLICT(source)
                DO UPDATE SET
                    status = excluded.status,
                    checked = now()
            """, (name, error))


# SCAN ALL SOURCES

def scan():
    with LOCK:
        verified_sources = list(sources())
        discovery_status = (
            f"OK: {len(verified_sources)} employer-owned ATS boards confirmed"
            if verified_sources else
            "ERROR: no employer-to-ATS links could be confirmed"
        )
        with db() as c:
            c.execute("""
                INSERT INTO health(source, status)
                VALUES(%s, %s)
                ON CONFLICT(source)
                DO UPDATE SET status = excluded.status, checked = now()
            """, ("employer-discovery", discovery_status))

        if not verified_sources:
            return

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(scan_source, verified_sources))


# EXCEL HELPERS

def safe(v):

    s = str(v if v is not None else "")

    if s.startswith(
        ("=", "+", "-", "@", "\t", "\r")
    ):
        return "'" + s

    return s


def sheet(w, name, rows, cols):

    s = w.create_sheet(name)

    s.append(cols)

    for r in rows:
        s.append([
            safe(r.get(k)) for k in cols
        ])

    if "url" in cols:
        for cells in s.iter_rows(min_row=2, min_col=cols.index("url") + 1,
                                 max_col=cols.index("url") + 1):
            cell = cells[0]
            if isinstance(cell.value, str) and cell.value.startswith("https://"):
                cell.hyperlink = cell.value
                cell.style = "Hyperlink"

    for cell in s[1]:

        cell.font = Font(
            bold=True,
            color="FFFFFF"
        )

        cell.fill = PatternFill(
            "solid",
            fgColor="17365D"
        )

    s.freeze_panes = "A2"
    s.auto_filter.ref = s.dimensions

    for col in s.columns:

        s.column_dimensions[
            col[0].column_letter
        ].width = min(
            65,
            max(
                15,
                max(
                    len(str(x.value or ""))
                    for x in col
                ) + 2
            )
        )


def application_available(url):
    # Only known public ATS hosts; never follow arbitrary redirects.
    try:
        p = urlsplit(url)
        if (p.scheme != "https" or p.username or p.password
                or p.port not in (None, 443)
                or p.hostname not in {"jobs.ashbyhq.com", "boards.greenhouse.io",
                                      "job-boards.greenhouse.io", "jobs.lever.co",
                                      "jobs.eu.lever.co"}):
            return False
        with requests.get(url, timeout=(5, 12), allow_redirects=False,
                          stream=True) as response:
            if response.status_code != 200:
                return False
            body = next(response.iter_content(chunk_size=65536), b"").lower()
            return bool(body) and not any(marker in body for marker in (
                b"this job is no longer available", b"job posting not found",
                b"this position has been filled", b"job is no longer accepting"))
    except (requests.RequestException, ValueError):
        return False


def internship_title(title):
    return bool(re.search(r"\b(?:intern|internship|internships|trainee|apprentice)\b", title or "", re.I))


INDIA_LOCATION = re.compile(
    r"\b(?:india|bengaluru|bangalore|hyderabad|chennai|pune|mumbai|"
    r"new delhi|delhi|noida|gurugram|gurgaon|kolkata|ahmedabad|"
    r"kochi|cochin|thiruvananthapuram|trivandrum|coimbatore|"
    r"vijayawada|visakhapatnam|vizag|bhubaneswar|indore|jaipur|"
    r"mysuru|mysore|chandigarh|lucknow|andhra pradesh|telangana|"
    r"karnataka|tamil nadu|maharashtra|kerala|gujarat|odisha)\b", re.I
)

TECH_MATCH = re.compile(
    r"\b(?:ai|ml|dl|llm|nlp|genai|sde|devops|software|developer|"
    r"frontend|backend|full.stack|computer vision|machine learning|"
    r"deep learning|artificial intelligence|data science|data scientist|"
    r"data engineer|data analyst|cloud|cybersecurity|security engineer|"
    r"platform engineer|qa|automation|site reliability|computer science)\b", re.I
)


NON_TECH = re.compile(r"\b(?:recruitment|recruiter|talent acquisition|human resources|hr|sales|marketing|content writer|content writing|account executive|customer support)\b", re.I)


def personal_match(r):
    location = r.get("location") or ""
    title = r.get("title") or ""
    restricted = bool(re.search(
        r"\b(?:excluding|except|outside|not in|non.india)\b", location, re.I
    ))
    india = bool(INDIA_LOCATION.search(location)) and not restricted
    remote = bool(re.search(r"\bremote\b", location, re.I))
    senior = bool(re.search(
        r"\b(?:senior|staff|principal|director|manager|lead|head|sr|architect)\b",
        title, re.I
    ))
    early = internship_title(title) or bool(re.search(
        r"\b(?:junior|graduate|entry.level|fresher|new grad|early.career)\b",
        title, re.I
    ))
    relevant = bool(TECH_MATCH.search(title)) and not NON_TECH.search(title)
    eligibility = "India listed in location" if india else "Not confirmed"
    score = (35 * india + 25 * early + 40 * relevant) if relevant and not senior else 0
    return dict(r, india_eligibility=eligibility, match_score=score,
                personal_match=india and early and relevant and not senior,
                remote_india_candidate=india and remote)


def posted_in_window(r, cutoff):

    try:

        d = datetime.fromisoformat(
            r["posted"].replace("Z", "+00:00")
        )

        return (
            d.tzinfo is not None
            and cutoff - timedelta(hours=24)
            <= d < cutoff
            and r["status"] == "Listed in official feed"
        )

    except (
        ValueError,
        TypeError,
        AttributeError
    ):
        return False


# GENERATE AND PERMANENTLY STORE REPORT

def report(send=True):

    cutoff = datetime.now(IST)
    day = cutoff.date()

    path = REPORTS / f"JobRadar_{day}.xlsx"

    active_days = 30
    evidence_minutes = 30

    with LOCK, db() as c:

        rows = c.execute("""
            SELECT * FROM jobs
            WHERE last_seen >= now() - interval '24 hours'
               OR reported = %s
            ORDER BY first_seen DESC
        """, (day,)).fetchall()

        health_rows = c.execute("""
            SELECT * FROM health
            ORDER BY source
        """).fetchall()

        w = Workbook()
        w.remove(w.active)

        cols = [
            "company",
            "title",
            "location",
            "url",
            "source",
            "posted",
            "first_seen",
            "last_seen",
            "status",
            "publication_status",
            "verification_status"
        ]

        personal_cols = cols + [
            "india_eligibility",
            "match_score"
        ]

        healthy = {
            h["source"]: h["checked"]
            for h in health_rows
            if str(h["status"]).startswith("OK:")
            and h["checked"] >= cutoff - timedelta(
                minutes=evidence_minutes
            )
        }

        rejected = {}

        def reject(reason):
            rejected[reason] = rejected.get(reason, 0) + 1

        def publication_date(row):
            try:
                value = datetime.fromisoformat(
                    str(row.get("posted") or "").replace(
                        "Z", "+00:00"
                    )
                )

                if value.tzinfo is None or value > cutoff:
                    return None

                return value

            except (ValueError, TypeError):
                return None

        def is_fresher(title):
            return bool(re.search(
                r"\b(?:fresher|graduate|junior|"
                r"entry.level|new grad|associate|"
                r"trainee|apprentice)\b",
                title or "",
                re.I
            ))

        def is_ai_ml(title):
            return bool(re.search(
                r"\b(?:ai|ml|llm|nlp|genai)\b|"
                r"artificial intelligence|"
                r"machine learning|deep learning|"
                r"generative ai|computer vision|"
                r"data science|data scientist|"
                r"applied scientist|"
                r"research scientist",
                title or "",
                re.I
            ))

        def is_software(title):
            return bool(re.search(
                r"software|developer|frontend|"
                r"backend|full.stack|devops|"
                r"cloud engineer|platform engineer|"
                r"security engineer|data engineer|"
                r"site reliability",
                title or "",
                re.I
            ))

        def is_senior(title):
            return bool(re.search(
                r"\b(?:senior|staff|principal|"
                r"director|manager|lead|head|"
                r"sr|architect)\b",
                title or "",
                re.I
            ))

        unique = {}
        needs_review = []

        for original in rows:

            r = dict(original)

            if r["status"] != "Listed in official feed":
                reject("Not active in official feed")
                continue

            if (
                r["source"] not in healthy
                or r["last_seen"] < cutoff - timedelta(
                    minutes=evidence_minutes
                )
            ):
                reject("Source evidence not recent")
                continue

            key = canonical_url(r["url"])

            if key in unique:
                reject("Duplicate application URL")
                continue

            published = publication_date(r)

            if published is None:

                r["publication_status"] = (
                    "Publication date unverified"
                )

            elif published >= cutoff - timedelta(hours=24):

                r["publication_status"] = (
                    "Published within 24 hours"
                )

            elif published >= cutoff - timedelta(
                days=active_days
            ):

                r["publication_status"] = (
                    "Published within 30 days"
                )

            else:

                r["publication_status"] = (
                    "Published more than 30 days ago"
                )

            r["verification_status"] = (
                "Recently observed in ATS feed; "
                "application page not independently checked"
            )

            unique[key] = r

        active = [
            personal_match(r)
            for r in unique.values()
        ]

        # Verify application pages for fresh opportunities
        # and relevant India early-career candidates.
        # Other jobs retain an explicit feed-only status.

        candidates = [
            r for r in active
            if (
                r["publication_status"]
                == "Published within 24 hours"
                or r["personal_match"]
            )
        ]

        candidates.sort(
            key=lambda r: (
                r["personal_match"],
                r["match_score"]
            ),
            reverse=True
        )

        # Limit individual page checks to control runtime.
        max_checks = int(
            os.getenv("MAX_APPLICATION_CHECKS", "150")
        )

        candidates = candidates[:max(0, max_checks)]

        failed_urls = set()

        with ThreadPoolExecutor(max_workers=6) as pool:

            results = pool.map(
                application_available,
                [r["url"] for r in candidates]
            )

            for r, ok in zip(candidates, results):

                if ok:

                    r["verification_status"] = (
                        "ATS listing and application page reachable"
                    )

                else:

                    r["verification_status"] = (
                        "Application availability not confirmed (unsupported host, HTTP error or closure signal)"
                    )

                    failed_urls.add(
                        canonical_url(r["url"])
                    )

                    needs_review.append(r)

                    reject(
                        "Application availability not confirmed"
                    )

        # Keep feed-listed jobs visible even if the page check is inconclusive.
        # Never promote them to verified matches solely on feed evidence.
        potential_matches = sorted(
            [r for r in active if r["personal_match"]],
            key=lambda r: r["match_score"], reverse=True
        )

        fresh = [
            r for r in active
            if r["publication_status"]
            == "Published within 24 hours"
            and r["verification_status"]
            == "ATS listing and application page reachable"
            and (
                r["reported"] is None
                or r["reported"] == day
            )
        ]

        active_30 = [
            r for r in active
            if r["publication_status"] in (
                "Published within 24 hours",
                "Published within 30 days"
            )
        ]

        date_unverified = [
            r for r in active
            if r["publication_status"]
            == "Publication date unverified"
        ]

        internships = [
            r for r in active
            if internship_title(r["title"])
            and not is_senior(r["title"])
        ]

        india_jobs = [
            r for r in active
            if r["india_eligibility"]
            == "India listed in location"
        ]

        remote_india = [
            r for r in active
            if r["remote_india_candidate"]
        ]

        ai_ml = [
            r for r in active
            if is_ai_ml(r["title"])
        ]

        software = [
            r for r in active
            if is_software(r["title"])
        ]

        freshers = [
            r for r in active
            if is_fresher(r["title"])
            and not is_senior(r["title"])
        ]

        best_matches = sorted(
            [
                r for r in active
                if r["personal_match"]
                and r["verification_status"]
                == "ATS listing and application page reachable"
            ],
            key=lambda r: r["match_score"],
            reverse=True
        )

        india_internships = [
            r for r in internships
            if r["india_eligibility"]
            == "India listed in location"
        ]

        technical_internships = [r for r in india_internships
                                 if r["personal_match"]]

        summary = [
            ("Report date", str(day)),
            ("Database records considered", len(rows)),
            ("Recently observed active listings", len(active)),
            ("Fresh jobs", len(fresh)),
            ("Active 30-day jobs", len(active_30)),
            ("Internships", len(internships)),
            ("India internships", len(india_internships)),
            ("India candidates", len(india_jobs)),
            ("Remote India candidates", len(remote_india)),
            ("AI ML DL jobs", len(ai_ml)),
            ("Software jobs", len(software)),
            ("Fresher candidates", len(freshers)),
            ("Best matches", len(best_matches)),
            ("Potential matches (eligibility unconfirmed)", len(potential_matches)),
            ("India technical internships", len(technical_internships)),
            ("Publication date unverified", len(date_unverified)),
            ("Application pages checked", len(candidates)),
            ("Application checks unsuccessful", len(needs_review)),
            ("Recently healthy sources", len(healthy)),
            ("Employer ownership", "Official careers-page ATS link confirmed for scanned sources"),
            ("Eligibility", "India country/city/state and title evidence only; confirm requirements with employer"),
        ]

        sheet(
            w,
            "Dashboard",
            [
                {"metric": metric, "value": value}
                for metric, value in summary
            ],
            ["metric", "value"]
        )

        sheet(w, "New Jobs", fresh, personal_cols)

        sheet(
            w, "Active 30 Days",
            active_30, personal_cols
        )

        sheet(
            w, "Internships",
            internships, personal_cols
        )

        sheet(
            w, "India Internships",
            india_internships, personal_cols
        )

        sheet(
            w, "Best Matches",
            best_matches, personal_cols
        )

        sheet(w, "Potential Matches", potential_matches, personal_cols)
        sheet(w, "India Technical Internships", technical_internships, personal_cols)

        sheet(
            w, "India Candidates",
            india_jobs, personal_cols
        )

        sheet(
            w, "Remote India Candidates",
            remote_india, personal_cols
        )

        sheet(
            w, "AI ML DL",
            ai_ml, personal_cols
        )

        sheet(
            w, "Software Jobs",
            software, personal_cols
        )

        sheet(
            w, "Fresher Jobs",
            freshers, personal_cols
        )

        sheet(
            w, "Date Unverified",
            date_unverified, personal_cols
        )

        sheet(
            w, "Needs Review",
            needs_review, personal_cols
        )

        sheet(
            w,
            "Rejection Summary",
            [
                {"status": reason, "count": count}
                for reason, count in sorted(
                    rejected.items()
                )
            ],
            ["status", "count"]
        )

        sheet(
            w,
            "Source Health",
            health_rows,
            ["source", "status", "checked"]
        )

        w.save(path)

        excel_content = path.read_bytes()

        with c.cursor() as cur:

            cur.executemany("""
                UPDATE jobs
                SET reported = %s
                WHERE id = %s
                AND reported IS NULL
            """, [
                (day, r["id"])
                for r in fresh
            ])

        c.execute("""
            INSERT INTO reports (
                day, path, content
            )
            VALUES (%s, %s, %s)
            ON CONFLICT(day)
            DO UPDATE SET
                path = excluded.path,
                content = excluded.content
        """, (
            day,
            str(path),
            excel_content
        ))

        print("========== JOBRADAR REPORT ==========")

        for metric, value in summary:
            print(f"{metric}: {value}")

        print(f"Excel saved: {path}")
        print(f"Excel size: {len(excel_content)} bytes")

    if send:
        deliver(day, path)

    return path

# V3 dated export helper. Does not certify the legacy report's rows.
def dated_verified_workbook(day, rows):
    """Build a single-sheet export from explicitly verified records only."""
    w = Workbook()
    w.remove(w.active)
    required = ("company", "title", "location", "url", "source",
                "employer_evidence_url", "verified_at", "eligibility")
    accepted = {}
    for row in rows:
        if row.get("verification_status") != "Verified employer and open vacancy":
            continue
        if not all(row.get(k) for k in required):
            continue
        if any(str(row[k]).strip().lower() in ("unknown", "not verified", "not disclosed")
               for k in required):
            continue
        if urlsplit(row["url"]).scheme != "https":
            continue
        accepted.setdefault(canonical_url(row["url"]), row)
    sheet(w, day.strftime("%d-%m-%Y"), list(accepted.values()), [
        "company", "title", "location", "eligibility", "experience",
        "salary", "posted", "deadline", "source", "url",
        "employer_evidence_url", "verified_at", "verification_status", "discovery_source"])
    return w


# EMAIL DELIVERY

def deliver(day, path):

    if not os.getenv("SMTP_HOST"):
        return

    with db() as c:

        record = c.execute("""
            SELECT delivered, content
            FROM reports
            WHERE day = %s
        """, (day,)).fetchone()

        if not record or record["delivered"]:
            return

        content = record["content"]

        if content is None:
            content = path.read_bytes()

        m = EmailMessage()

        m["Subject"] = (
            f"JobRadar daily report {day}"
        )

        m["From"] = os.environ["SMTP_USER"]
        m["To"] = os.environ["REPORT_TO"]

        m.set_content(
            "Daily job report attached. "
            "Check Source Health for collection failures."
        )

        m.add_attachment(
            bytes(content),
            maintype="application",
            subtype=(
                "vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            filename=path.name
        )

        with smtplib.SMTP_SSL(
            os.environ["SMTP_HOST"],
            int(os.getenv("SMTP_PORT", "465")),
            timeout=30
        ) as s:

            s.login(
                os.environ["SMTP_USER"],
                os.environ["SMTP_PASSWORD"]
            )

            s.send_message(m)

        c.execute("""
            UPDATE reports
            SET delivered = TRUE
            WHERE day = %s
        """, (day,))


# AUTOMATIC SCHEDULER

@asynccontextmanager
async def lifespan(app):

    init()

    scheduler = BackgroundScheduler(
        timezone=IST
    )

    # Persistent server scheduling only.
    # Vercel should use the GitHub Actions workflow.

    if not os.getenv("VERCEL"):

        scheduler.add_job(
            scan,
            "cron",
            hour="6,10,13,16",
            minute=0,
            max_instances=1,
            coalesce=True
        )

        scheduler.add_job(
            scan,
            "cron",
            hour=17,
            minute=15,
            max_instances=1
        )

        scheduler.add_job(
            report,
            "cron",
            hour=18,
            minute=0,
            misfire_grace_time=3600
        )

        scheduler.start()

    try:
        yield

    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)


# FASTAPI APPLICATION

app = FastAPI(
    title="JobRadar AI",
    version="1.1.0",
    lifespan=lifespan
)


# JOB LISTINGS API

@app.get("/jobs")
def jobs(limit: int = 100, offset: int = 0):

    if not 1 <= limit <= 1000 or offset < 0:
        raise HTTPException(status_code=400, detail="Invalid pagination")

    with db() as c:

        return c.execute("""
            SELECT * FROM jobs
            ORDER BY first_seen DESC
            LIMIT %s OFFSET %s
        """, (limit, offset)).fetchall()


# SOURCE HEALTH API

@app.get("/health")
def health():

    with db() as c:

        return c.execute("""
            SELECT * FROM health
            ORDER BY source
        """).fetchall()


# REPORT LIST API

@app.get("/reports")
def reports():

    with db() as c:

        return c.execute("""
            SELECT day, delivered
            FROM reports
            ORDER BY day DESC
        """).fetchall()


# PERMANENT EXCEL DOWNLOAD API

@app.get("/reports/{day}")
def download(day: str):

    try:

        if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", day
        ):
            raise ValueError()

        report_day = date.fromisoformat(day)

    except ValueError:

        raise HTTPException(
            status_code=400,
            detail="Invalid date. Use YYYY-MM-DD."
        )

    with db() as c:

        record = c.execute("""
            SELECT content
            FROM reports
            WHERE day = %s
        """, (report_day,)).fetchone()

    if record is None:

        raise HTTPException(
            status_code=404,
            detail="Report has not been generated."
        )

    content = record["content"]

    # Support older reports if the local file still exists.

    if content is None:

        path = REPORTS / f"JobRadar_{day}.xlsx"

        if not path.is_file():

            raise HTTPException(
                status_code=404,
                detail=(
                    "Old report file is unavailable. "
                    "Run the daily report workflow again."
                )
            )

        content = path.read_bytes()

        with db() as c:

            c.execute("""
                UPDATE reports
                SET content = %s
                WHERE day = %s
            """, (content, report_day))

    return Response(
        content=bytes(content),
        media_type=EXCEL_TYPE,
        headers={
            "Content-Disposition":
                f'attachment; filename="JobRadar_{day}.xlsx"',
            "Cache-Control": "no-store"
        }
    )


# MANUAL SCAN API

@app.post("/scan")
def run_scan(authorization: str = Header(default="")):

    token = os.getenv("SCAN_API_TOKEN")
    if not token or not hmac.compare_digest(authorization, "Bearer " + token):
        raise HTTPException(status_code=401, detail="Unauthorized")

    threading.Thread(
        target=scan,
        daemon=True
    ).start()

    return {"queued": True}
