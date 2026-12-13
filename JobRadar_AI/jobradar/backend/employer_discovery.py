"""Account-free, fail-closed source discovery from curated official domains."""
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin
import requests

SEEDS = [
    ("Cloudflare", "https://www.cloudflare.com/careers/jobs/", "greenhouse:cloudflare"),
    ("Stripe", "https://stripe.com/jobs/search", "greenhouse:stripe"),
    ("Anthropic", "https://www.anthropic.com/careers", "greenhouse:anthropic"),
    ("OpenAI", "https://openai.com/careers/search/", "ashby:openai"),
]

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
    def handle_starttag(self, tag, attrs):
        if tag in ("a", "iframe"):
            self.urls.extend(v for k, v in attrs if k in ("href", "src") and v)

def matches(url, source):
    kind, board = source.split(":", 1)
    p = urlsplit(url)
    hosts = {"greenhouse": ("boards.greenhouse.io", "job-boards.greenhouse.io"),
             "lever": ("jobs.lever.co",), "ashby": ("jobs.ashbyhq.com",)}
    return (p.scheme == "https" and p.netloc in hosts.get(kind, ())
            and p.path.strip("/").split("/")[0] == board)

def discover():
    registry = {}
    for company, url, source in SEEDS:
        try:
            response = requests.get(url, timeout=20, allow_redirects=False,
                                    headers={"User-Agent": "JobRadar source verification"})
            if response.status_code != 200:
                print(f"Source not confirmed: {company}, HTTP {response.status_code}")
                continue
            parser = Links()
            parser.feed(response.text)
            proof = next((urljoin(url, link) for link in parser.urls
                          if matches(urljoin(url, link), source)), None)
            if not proof:
                print(f"Source not confirmed: {company}, no direct ATS link")
                continue
            registry[source] = dict(company=company, official_careers_url=url,
                                    reviewed_at=datetime.now(timezone.utc).isoformat(),
                                    board_evidence_url=proof)
        except (requests.RequestException, ValueError) as exc:
            print(f"Source not confirmed: {company}, {type(exc).__name__}")
    return registry
