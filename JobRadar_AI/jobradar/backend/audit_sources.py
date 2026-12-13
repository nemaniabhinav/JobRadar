"""Audit employer candidates and external-source integration readiness."""
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests

from employer_discovery import SEEDS, discover
from external_source_policy import integration_status


# Independently researched candidates, never passed to the report generator.
# Require both an exact provider-to-employer redirect and provider metadata.
REVERSE_CANDIDATES = {
    "Cloudflare": ("cloudflare", "https://www.cloudflare.com/careers/#open-roles"),
    "Stripe": ("stripe", "https://stripe.com/jobs/search"),
}


def reverse_board_evidence(company, http_get=requests.get):
    board, expected = REVERSE_CANDIDATES[company]
    url = f"https://job-boards.greenhouse.io/{board}"
    api = f"https://boards-api.greenhouse.io/v1/boards/{board}"
    result = {
        "company": company, "source": f"greenhouse:{board}",
        "provider_board_url": url, "expected_redirect": expected,
        "provider_metadata_url": api,
        "status": "unconfirmed", "ingestion_authorized": False,
    }
    try:
        response = http_get(url, timeout=(5, 15), allow_redirects=False)
        destination = urljoin(url, response.headers.get("Location", ""))
        result["observed_redirect"] = destination
        if response.status_code not in (301, 302, 303, 307, 308):
            result["reason"] = "No provider redirect"
            return result
        if destination.rstrip("/") != expected.rstrip("/"):
            result["reason"] = "Unexpected redirect destination"
            return result
        metadata = http_get(api, timeout=(5, 15), allow_redirects=False)
        if metadata.status_code != 200:
            result["reason"] = "Provider metadata unavailable"
            return result
        data = metadata.json()
        name = data.get("name") if isinstance(data, dict) else None
        result["provider_board_name"] = name
        if not isinstance(name, str) or name.strip().casefold() != company.casefold():
            result["reason"] = "Provider name does not match"
            return result
        result["status"] = "corroborated_reverse_redirect_and_metadata"
    except (requests.RequestException, ValueError, TypeError):
        result["reason"] = "Provider verification request failed"
    return result


def audit():
    verified = discover()
    candidates = [
        {"company": company, "official_careers_url": url}
        for company, url in SEEDS
    ]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "candidate_employers": len(candidates),
        "verified_board_count": len(verified),
        "candidates": candidates,
        "verified_sources": verified,
        "supplemental_board_evidence": [reverse_board_evidence(company) for company in REVERSE_CANDIDATES],
        "external_integrations": integration_status(),
        "verification_rule": (
            "Direct HTTPS link to an exact recognized ATS host and board "
            "slug from the official employer careers page."
        ),
    }


if __name__ == "__main__":
    result = audit()
    output = Path("source-audit.json")
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({
        "candidate_employers": result["candidate_employers"],
        "verified_board_count": result["verified_board_count"],
        "verified_sources": result["verified_sources"],
        "supplemental_board_evidence": result["supplemental_board_evidence"],
        "external_integrations": result["external_integrations"],
        "output": str(output),
    }, indent=2))
