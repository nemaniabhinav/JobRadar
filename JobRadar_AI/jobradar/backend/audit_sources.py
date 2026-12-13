"""Audit employer candidates by checking official careers-page ATS links.

This audit never treats guessed ATS slugs or public feed availability as proof.
Only direct links found on an employer's official HTTPS careers page are emitted
as verified employer-to-board evidence.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from employer_discovery import SEEDS, discover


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
        "output": str(output),
    }, indent=2))
