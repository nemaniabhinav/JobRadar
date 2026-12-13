"""Audit employer candidates and external-source integration readiness."""
import json
from datetime import datetime, timezone
from pathlib import Path

from employer_discovery import SEEDS, discover
from external_source_policy import integration_status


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
        "external_integrations": result["external_integrations"],
        "output": str(output),
    }, indent=2))
