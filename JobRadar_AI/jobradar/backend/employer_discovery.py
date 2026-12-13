"""Fail-closed discovery of ATS boards linked from official employer career pages.

Employer career pages are candidate entry points, not proof by themselves.
A board is returned only when that official page links directly to a recognized
HTTPS ATS host. Board slugs are extracted from the link, never guessed.
"""
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests


# Candidate employer pages only. Their ATS provider and board slug are discovered
# from links on the official page at runtime.
SEEDS = [
    ("Cloudflare", "https://www.cloudflare.com/careers/jobs/"),
    ("Stripe", "https://stripe.com/jobs/search"),
    ("Anthropic", "https://www.anthropic.com/careers"),
    ("OpenAI", "https://openai.com/careers/search/"),
]

ATS_HOSTS = {
    "greenhouse": {"boards.greenhouse.io", "job-boards.greenhouse.io"},
    "lever": {"jobs.lever.co", "jobs.eu.lever.co"},
    "ashby": {"jobs.ashbyhq.com"},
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
        # HTMLParser sends self-closing iframe embeds here rather than
        # handle_starttag; these can be the only ATS link on a careers page.
        self._capture(tag, attrs)


def source_for_url(url):
    """Extract a recognized ATS provider and first path-segment board slug."""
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
                if board not in (".", "..") and len(board) <= 120:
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
                # A single ATS board cannot silently represent two different
                # employers. Remove ambiguous mappings and keep them rejected,
                # even if a later candidate repeats the same board.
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
            # Fail closed: unavailable pages never create a trusted source.
            continue
    return registry
