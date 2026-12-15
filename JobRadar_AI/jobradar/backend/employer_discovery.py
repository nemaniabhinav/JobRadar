"""Fail-closed discovery of ATS boards linked from official employer career pages.

The checked-in employer registry contains candidate careers pages, not verified
ATS mappings. A board is trusted only after its official page links directly to
a recognized HTTPS ATS host at runtime.
"""
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import requests


REGISTRY_PATH = Path(__file__).with_name("employer_registry.json")


def load_registry(path=REGISTRY_PATH):
    """Load candidate employer career pages; never load pre-verified board claims."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        return []
    entries = data.get("employers")
    if not isinstance(entries, list):
        return []

    seeds = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        company = entry.get("company")
        careers_url = entry.get("careers_url")
        if not isinstance(company, str) or not company.strip():
            continue
        if not isinstance(careers_url, str) or not careers_url.strip():
            continue
        if company.strip().casefold() in seen:
            continue
        seen.add(company.strip().casefold())
        seeds.append((company.strip(), careers_url.strip()))
    return seeds


# Candidate employer pages only. Their ATS provider and board slug are discovered
# from direct links on the official page at runtime; no board slug is guessed.
SEEDS = load_registry()

ATS_HOSTS = {
    "greenhouse": {"boards.greenhouse.io", "job-boards.greenhouse.io"},
    "lever": {"jobs.lever.co", "jobs.eu.lever.co"},
    "ashby": {"jobs.ashbyhq.com"},
    "smartrecruiters": {"jobs.smartrecruiters.com", "careers.smartrecruiters.com"},
    "workable": {"apply.workable.com"},
}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def _capture(self, tag, attrs):
        if tag in ("a", "iframe"):
            self.urls.extend(
                value for key, value in attrs
                if key in ("href", "src") and value
            )

    def handle_starttag(self, tag, attrs):
        self._capture(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._capture(tag, attrs)


def source_for_url(url):
    """Extract an ATS board token, including explicit Greenhouse embedded boards."""
    try:
        parsed = urlsplit(url)
        if (parsed.scheme.lower() != "https" or parsed.username
                or parsed.password or parsed.port not in (None, 443)):
            return None
        host = (parsed.hostname or "").lower()
        segments = [part for part in parsed.path.split("/") if part]
        if not segments:
            return None
        for kind, hosts in ATS_HOSTS.items():
            if host in hosts:
                board = segments[0]
                if kind == "greenhouse" and board.casefold() == "embed":
                    # Embedded boards carry the public board token in the
                    # "for" query parameter, not in the first path segment.
                    if segments != ["embed", "job_board"]:
                        return None
                    tokens = parse_qs(parsed.query, keep_blank_values=True).get("for", [])
                    if len(tokens) != 1:
                        return None
                    board = tokens[0]
                if kind == "greenhouse" and board.casefold() in {"embed", "internal"}:
                    return None
                if re.fullmatch(r"[A-Za-z0-9_-]{1,120}", board):
                    return f"{kind}:{board}"
    except (ValueError, AttributeError):
        return None
    return None


def matches(url, source):
    """Return true only for the exact HTTPS ATS host and board slug."""
    try:
        expected_kind, expected_board = source.split(":", 1)
        actual = source_for_url(url)
        if actual is None:
            return False
        actual_kind, actual_board = actual.split(":", 1)
        return (actual_kind == expected_kind
                and actual_board.casefold() == expected_board.casefold())
    except (ValueError, AttributeError):
        return False


def discover(seeds=None, http_get=requests.get):
    """Return employer-to-board evidence; skip every unproven candidate."""
    registry = {}
    conflicted = set()
    for seed in (SEEDS if seeds is None else seeds):
        try:
            if len(seed) == 2:
                company, careers_url = seed
                expected_source = None
            elif len(seed) == 3:
                company, careers_url, expected_source = seed
            else:
                continue

            page = urlsplit(careers_url)
            if (page.scheme.lower() != "https" or not page.hostname
                    or page.username or page.password
                    or page.port not in (None, 443)):
                continue

            response = http_get(
                careers_url,
                timeout=(5, 20),
                allow_redirects=False,
                headers={"User-Agent": "JobRadar source verification/1.0"},
            )
            if response.status_code != 200:
                continue

            parser = Links()
            parser.feed(response.text)
            for link in parser.urls:
                evidence = urljoin(careers_url, link)
                source = source_for_url(evidence)
                if source is None:
                    continue
                if expected_source is not None and source.casefold() != expected_source.casefold():
                    continue
                key = source.casefold()
                if key in conflicted:
                    continue
                previous = registry.get(source)
                if previous and previous["company"].casefold() != company.casefold():
                    registry.pop(source, None)
                    conflicted.add(key)
                    continue
                registry[source] = {
                    "company": company,
                    "official_careers_url": careers_url,
                    "reviewed_at": datetime.now(timezone.utc).isoformat(),
                    "board_evidence_url": evidence,
                }
        except (requests.RequestException, ValueError, TypeError):
            continue
    return registry
