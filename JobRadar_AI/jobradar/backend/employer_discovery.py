"""Fail-closed discovery of ATS boards linked from official employer career pages.

Seed entries are candidates only. A board is returned only when the official
career page contains a direct HTTPS link to the exact configured ATS board.
"""
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests


SEEDS = [
    ("Cloudflare", "https://www.cloudflare.com/careers/jobs/", "greenhouse:cloudflare"),
    ("Stripe", "https://stripe.com/jobs/search", "greenhouse:stripe"),
    ("Anthropic", "https://www.anthropic.com/careers", "greenhouse:anthropic"),
    ("OpenAI", "https://openai.com/careers/search/", "ashby:openai"),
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

    def handle_starttag(self, tag, attrs):
        if tag in ("a", "iframe"):
            self.urls.extend(
                value for key, value in attrs
                if key in ("href", "src") and value
            )


def matches(url, source):
    """Return true only for the exact HTTPS ATS board host and slug."""
    try:
        kind, board = source.split(":", 1)
        parsed = urlsplit(url)
        if (kind not in ATS_HOSTS or parsed.scheme.lower() != "https"
                or parsed.hostname not in ATS_HOSTS[kind]
                or parsed.username or parsed.password
                or parsed.port not in (None, 443)):
            return False
        segments = [part for part in parsed.path.split("/") if part]
        return bool(segments) and segments[0].casefold() == board.casefold()
    except (ValueError, AttributeError):
        return False


def discover(seeds=None, http_get=requests.get):
    """Return verified source metadata; failed or ambiguous candidates are omitted."""
    registry = {}
    for company, careers_url, source in (SEEDS if seeds is None else seeds):
        try:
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
            evidence = next(
                (urljoin(careers_url, link) for link in parser.urls
                 if matches(urljoin(careers_url, link), source)),
                None,
            )
            if evidence is None:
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
